"""tools/arcgis（ArcGIS でテーブルを作り、ポータルに公開するスクリプト）がプラグインの期待と合っているか。

ArcPy はないので、ArcPy の呼び出しは小さな偽物で確かめる。テーブルの定義は README の表（プラグインの既定と照合済み、
test_readme_tables.py）と 1 属性ずつ同じであること。
"""
from __future__ import annotations

import argparse
import contextlib
import os
import re
import sys
from types import SimpleNamespace

import pytest

from mikage.core import edit_stamp, roles
from mikage.core.config import load_jsonc, parse_config_text

from .test_readme_tables import DEFAULTS, NAME, _section, _tables

TOOLS = os.path.join(os.path.dirname(__file__), "..", "..", "tools", "arcgis")
sys.path.insert(0, os.path.abspath(TOOLS))

import create_role_groups  # noqa: E402
import create_tables  # noqa: E402
import publish_service  # noqa: E402
import mikage_schema as schema  # noqa: E402

TYPES = {"Date": ("DATE", None), "Double": ("DOUBLE", None), "Integer": ("LONG", None), "SmallInteger": ("SHORT", None)}
#: Oracle・SQL Server・PostgreSQL の予約語のうち、属性名になりそうなもの。
RESERVED = {"MODE", "FILE", "DATE", "LEVEL", "SIZE", "USER", "COMMENT", "ORDER", "GROUP", "TABLE", "INDEX", "NUMBER",
            "UID", "ROWID", "SESSION", "ACCESS", "ROW", "ROWS", "START", "VALUE", "SHAPE", "OBJECTID", "PUBLIC"}
#: ArcSDE が形状（ST_Geometry）の中身に使う名前（Esri 「Words by reservation only」）。Oracle の予約語ではないが避ける。
ARCSDE_NAMES = {"FID", "AREA", "LEN", "POINTS", "NUMOFPTS", "ENTITY", "EMINX", "EMINY", "EMAXX", "EMAXY", "EMINZ", "EMAXZ",
                "MIN_MEASURE", "MAX_MEASURE"}


def _readme_overview() -> dict:
    """「テーブルの一覧」の表: テーブル → (形状, 読み書き)。"""
    out = {}
    for m in re.finditer(r"^\| \[`(TBL_\w+)`\]\([^)]*\) \| ([^|]+) \| ([^|]+) \|", _section(), re.MULTILINE):
        out[m.group(1)] = (m.group(2).strip(), m.group(3).strip())
    return out


def test_tables_are_the_readme_tables_in_order():
    readme = _tables(_section())
    assert [t.name for t in schema.TABLES] == list(readme)
    overview = _readme_overview()
    for table in schema.TABLES:
        shape, rw = overview[table.name]
        assert table.writable == rw.startswith("書き込み"), table.name
        expected = ("POLYGON" if shape.startswith("ポリゴン") else "POINT" if shape.startswith("ポイント") else
                    "POLYLINE" if shape.startswith("ライン") else "MULTIPATCH" if shape.startswith("マルチパッチ") else None)
        assert table.geometry == expected, table.name
        assert table.title in _section().split(f"### `{table.name}`", 1)[1].splitlines()[0], table.name


def test_fields_are_the_readme_rows():
    readme = _tables(_section())
    for table in schema.TABLES:
        rows = readme[table.name]
        assert [f.name for f in table.fields] == [r[0] for r in rows], table.name
        for f, row in zip(table.fields, rows):
            m = re.match(r"String\((\d+)\)$", row[2])
            assert (f.type, f.length) == (("TEXT", int(m.group(1))) if m else TYPES[row[2]]), f"{table.name}.{f.name}"
            assert f.alias == row[1], f"{table.name}.{f.name}"
            if table.name != "TBL_PLACE_NAME":  # 地名検索は役割ではなく `field` の順
                assert f.role == row[4], f"{table.name}.{f.name}"


def test_every_default_name_of_the_plugin_is_created():
    for table_name, defaults in DEFAULTS.items():
        fields = {f.role: f.name for f in schema.BY_NAME[table_name].fields}
        for role, name in defaults.items():
            assert fields.get(role) == name, f"{table_name} の {role}"


def test_writable_tables_get_the_edit_tracking_fields():
    assert {f.role: f.name for f in schema.EDIT_FIELDS} == edit_stamp.DEFAULT_FIELDS
    for table in schema.TABLES:
        names = [f.name for f in schema.all_fields(table)]
        has = set(edit_stamp.DEFAULT_FIELDS.values()) <= set(names)
        # (機能の使われ方: written, but never with the user name.)
        assert has == (table.writable and table.name != "TBL_FEATURE_USE"), table.name
        assert table.stamped == (table.name != "TBL_FEATURE_USE"), table.name
        assert [f.name for f in schema.all_fields(table, edit_tracking=False)] == [f.name for f in table.fields]


def test_names_follow_the_naming_rule():
    for table in schema.TABLES:
        assert NAME.match(table.name) and table.name.startswith("TBL_"), table.name
        names = [f.name for f in schema.all_fields(table)]
        assert len(names) == len(set(names)), table.name
        for name in names:
            assert NAME.match(name), f"{table.name}.{name}"
            assert name not in RESERVED | ARCSDE_NAMES, f"{table.name}.{name}"
        for field in table.indexes:
            assert field in names, f"{table.name} のインデックス {field}"
    index_names = [schema.index_name(t.name, f) for t in schema.TABLES for f in t.indexes]
    assert len(index_names) == len(set(index_names))
    assert all(NAME.match(n) for n in index_names)


def test_plugin_config_is_the_readme_example():
    example = _section().split("```jsonc\n", 1)[1].split("```", 1)[0]
    urls = {t: f"https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/{i}" for t, i in schema.layer_ids().items()}
    assert schema.plugin_config(urls) == load_jsonc(example)


def test_plugin_config_of_some_tables_reads_without_problems():
    import json
    urls = {"TBL_OBSERVATION": "https://gis.example/s/FeatureServer/7", "TBL_TAXONOMY": "https://gis.example/s/FeatureServer/9",
            "TBL_ALERT_LOG": "https://gis.example/s/FeatureServer/13"}
    config = schema.plugin_config(urls)
    assert set(config) == {"observationStores", "alertReports"}
    assert "areas" not in config["observationStores"][0]
    parsed, problems = parse_config_text(json.dumps(config, ensure_ascii=False))
    assert problems == []
    assert parsed.observation_stores[0].url.endswith("/7")
    _, problems = parse_config_text(json.dumps(schema.plugin_config({t.name: f"https://g/x/FeatureServer/{i}"
                                                                     for i, t in enumerate(schema.TABLES)}), ensure_ascii=False))
    assert problems == []


def test_the_layer_number_of_a_table_given_up_stays_vacant():
    ids = schema.layer_ids()
    # 26 was 担当 (TBL_USER_ROLE): the tables after it keep the numbers of the settings files in use.
    assert ids["TBL_INTEREST_AREA"] == 25 and ids["TBL_SATELLITE_OUTAGE"] == 27 and ids["TBL_USERS"] == 54
    assert 26 not in ids.values() and list(ids) == [t.name for t in schema.TABLES] and len(set(ids.values())) == len(ids)
    # Some tables only: one after another, as ArcGIS Pro numbers them.
    assert list(schema.layer_ids(schema.TABLES[20:30]).values()) == list(range(10))


# --- create_role_groups.py with a stand-in portal --------------------------------------------------------

class FakeGroups:
    """`gis.groups` of the ArcGIS API for Python: search (by words, not the whole title) and create."""

    def __init__(self):
        self.made: list = []

    def search(self, query, max_groups=0):
        words = query.split('"')[1].split()
        return [g for g in self.made if all(w in g.title for w in words)]

    def create(self, title, tags, snippet, description, access, is_invitation_only, auto_join, is_view_only):
        assert (access, is_view_only) == ("org", True)
        self.made.append(SimpleNamespace(id=f"id{len(self.made)}", title=title, isInvitationOnly=is_invitation_only, autoJoin=auto_join))
        return self.made[-1]


def test_the_groups_of_the_roles_are_made_once_and_joined_by_anyone(capsys, monkeypatch):
    import json
    assert schema.ROLE_NAMES == {role.code: role.name for role in roles.ROLES}
    gis = SimpleNamespace(groups=FakeGroups())
    gis.groups.made.append(SimpleNamespace(id="other", title="MIKAGE 管理者 の連絡", isInvitationOnly=True, autoJoin=False))
    monkeypatch.setattr(create_role_groups, "_gis", lambda args: gis)
    portal = ["--portal", "https://gis.example/portal/"]
    assert create_role_groups.main(portal + ["--dry-run"]) == 0 and len(gis.groups.made) == 1
    capsys.readouterr()
    assert create_role_groups.main(portal) == 0
    out = capsys.readouterr().out
    assert [g.title for g in gis.groups.made[1:]] == [f"MIKAGE {name}" for name in schema.ROLE_NAMES.values()]
    assert not [g for g in gis.groups.made[1:] if create_role_groups.joining_problem(g)]
    # What it prints is read by the plugin as it is.
    written = json.loads(out[out.index("{"):])
    written["signIn"] = [{"method": "saml", "portal": "https://gis.example/portal", "clientId": "abc"}]
    config, problems = parse_config_text(json.dumps(written))
    assert problems == [] and config.role_groups.groups["ADMIN"] == gis.groups.made[-1].id
    # Again: the same groups, one that cannot be joined told.
    gis.groups.made[1].isInvitationOnly = True
    assert create_role_groups.create_groups(gis) == config.role_groups.groups and len(gis.groups.made) == 8
    assert "招待された人だけのグループ" in capsys.readouterr().out
    # Two of one name: which one is not guessed.
    gis.groups.made.append(gis.groups.made[1])
    with pytest.raises(SystemExit):
        create_role_groups.create_groups(gis)


# --- create_tables.py with a stand-in ArcPy -------------------------------------------------------------

class FakeArcpy:
    """ArcPy の、create_tables.py が使うところだけ（ジオデータベースを辞書で持つ）。"""

    TYPES = {"TEXT": "String", "DATE": "Date", "DOUBLE": "Double", "LONG": "Integer", "SHORT": "SmallInteger"}

    def __init__(self, workspace):
        self.workspace = workspace
        self.tables: dict = {}
        self.calls: list = []
        m = SimpleNamespace(CreateFeatureclass=self._create_fc, CreateTable=self._create_table, AddField=self._add_field,
                            AlterField=self._alter_field, AddIndex=self._add_index, ChangePrivileges=self._privileges,
                            CalculateField=self._calculate, AddGlobalIDs=self._add_global_ids,
                            EnableAttachments=self._attachments)
        self.rows: dict = {}
        self.management = m
        self.da = SimpleNamespace(SearchCursor=self._search)
        #: グローバル ID を足しても付かない行がある表（行の数）。
        self.blank_global_ids: dict = {}
        #: 添付を使えるようにできないデータベース。
        self.no_attachments = False
        #: 排他のスキーマのロックが取れない表（サービスなどが使用中）: 属性・インデックスを足すと ERROR 000464。
        self.locked: set = set()

    def _name(self, path):
        return os.path.basename(path)

    def Exists(self, path):  # noqa: N802
        return path == self.workspace or self._name(path) in self.tables

    def _create_fc(self, workspace, name, geometry, spatial_reference=None, has_z=None):
        self.calls.append(("CreateFeatureclass", name, geometry))
        assert (has_z == "ENABLED") == (geometry == "MULTIPATCH"), name
        shape = {"POLYGON": "Polygon", "POINT": "Point", "POLYLINE": "Polyline", "MULTIPATCH": "MultiPatch"}[geometry]
        self.tables[name] = {"shape": shape, "fields": [SimpleNamespace(name="OBJECTID", type="OID", length=4, aliasName="OBJECTID"),
                                                        SimpleNamespace(name="SHAPE", type="Geometry", length=0, aliasName="SHAPE")],
                             "indexes": [], "alias": "", "grants": {}}

    def _create_table(self, workspace, name):
        self.calls.append(("CreateTable", name))
        self.tables[name] = {"shape": None, "fields": [SimpleNamespace(name="OBJECTID", type="OID", length=4, aliasName="OBJECTID")],
                             "indexes": [], "alias": "", "grants": {}}

    def _lock_error(self, path):
        if self._name(path) in self.locked:
            raise RuntimeError("ERROR 000464: Cannot get exclusive schema lock.  Either being edited or in use by another "
                               "application or service.\nFailed to execute (AddField).")

    def TestSchemaLock(self, path):  # noqa: N802
        return self._name(path) not in self.locked

    def _add_field(self, path, name, type_, field_length=None, field_alias="", field_is_nullable="NULLABLE"):
        self._lock_error(path)
        self.calls.append(("AddField", self._name(path), name))
        self.tables[self._name(path)]["fields"].append(
            SimpleNamespace(name=name, type=self.TYPES[type_], length=field_length or (255 if type_ == "TEXT" else 8), aliasName=field_alias))

    def _alter_field(self, path, field, new_field_alias=""):
        self.calls.append(("AlterField", self._name(path), field))
        for f in self.tables[self._name(path)]["fields"]:
            if f.name == field:
                f.aliasName = new_field_alias

    def _calculate(self, path, field, expression, expression_type="PYTHON3"):
        self.calls.append(("CalculateField", self._name(path), field, expression))
        source = re.fullmatch(r"!(\w+)!", expression).group(1)
        for row in self.rows.get(self._name(path), []):
            row[field] = row.get(source)

    def _add_index(self, path, fields, name, unique, ascending):
        self._lock_error(path)
        self.calls.append(("AddIndex", self._name(path), name))
        table = self.tables[self._name(path)]
        by_name = {f.name: f for f in table["fields"]}
        table["indexes"].append(SimpleNamespace(name=name, fields=[by_name[f] for f in fields]))

    def _add_global_ids(self, path):
        self._lock_error(path)
        self.calls.append(("AddGlobalIDs", self._name(path)))
        self.tables[self._name(path)]["fields"].append(SimpleNamespace(name="GLOBALID", type="GlobalID", length=38, aliasName="GLOBALID"))

    def _attachments(self, path):
        self._lock_error(path)
        if self.no_attachments:
            raise RuntimeError("ERROR 999999: attachments")
        self.calls.append(("EnableAttachments", self._name(path)))
        self.tables[self._name(path) + "__ATTACH"] = {"shape": None, "fields": [], "indexes": [], "alias": "", "grants": {}}

    @contextlib.contextmanager
    def _search(self, path, fields):
        assert fields == ["GLOBALID"]
        yield iter([("{1}",)] + [(None,)] * self.blank_global_ids.get(self._name(path), 0))

    def _privileges(self, path, user, view, edit):
        self.calls.append(("ChangePrivileges", self._name(path), user, view, edit))
        self.tables[self._name(path)]["grants"][user] = (view, edit)

    def Describe(self, path):  # noqa: N802
        t = self.tables[self._name(path)]
        has = any(f.type == "GlobalID" for f in t["fields"])
        return SimpleNamespace(dataType="FeatureClass" if t["shape"] else "Table", shapeType=t["shape"], hasGlobalID=has,
                               globalIDFieldName="GLOBALID" if has else "")

    def ListFields(self, path):  # noqa: N802
        return list(self.tables[self._name(path)]["fields"])

    def ListIndexes(self, path):  # noqa: N802
        return list(self.tables[self._name(path)]["indexes"])

    def AlterAliasName(self, path, alias):  # noqa: N802
        self.tables[self._name(path)]["alias"] = alias


def _run_all(arcpy, tables=None, **kw):
    report = create_tables.Report()
    for table in tables or schema.TABLES:
        create_tables.ensure_table(arcpy, arcpy.workspace, table, None, report, **kw)
    return report


def test_create_tables_makes_everything_and_a_second_run_changes_nothing(capsys):
    arcpy = FakeArcpy("C:/gis/owner.sde")
    report = _run_all(arcpy)
    assert report.warnings == []
    assert set(arcpy.tables) == set(schema.BY_NAME) | {f"{t.name}__ATTACH" for t in schema.TABLES if t.attachments}
    for table in schema.TABLES:
        made = arcpy.tables[table.name]
        assert made["shape"] == create_tables.SHAPE_TYPES.get(table.geometry)
        assert made["alias"] == table.title
        fields = {f.name: f for f in made["fields"]}
        for f in schema.all_fields(table):
            assert fields[f.name].type == FakeArcpy.TYPES[f.type] and fields[f.name].aliasName == f.alias
            if f.type == "TEXT":
                assert fields[f.name].length == f.length
        assert sorted(i.fields[0].name for i in made["indexes"]) == sorted(table.indexes)
        # (A table with attachments has one too: its files point at the row by it.)
        assert ("GLOBALID" in fields) == (table.name in schema.GLOBAL_ID_TABLES or table.attachments), table.name
    arcpy.calls.clear()
    report = _run_all(arcpy)
    assert arcpy.calls == [] and report.done == [] and report.warnings == []


def test_every_table_has_a_code_that_tells_its_rows_apart():
    """2026-12-25 tsudo「ミカゲで管理するデータは全て識別符号があるべき」: an ID of the row's own, or the GlobalID."""
    assert set(schema.ROW_CODES) | schema.GLOBAL_ID_TABLES == set(schema.BY_NAME)
    assert not set(schema.ROW_CODES) & schema.GLOBAL_ID_TABLES
    for table, column in schema.ROW_CODES.items():
        assert column in {f.name for f in schema.BY_NAME[table].fields}, table


def test_global_ids_are_added_and_the_rows_left_without_one_told():
    arcpy = FakeArcpy("C:/gis/owner.sde")
    table = schema.BY_NAME["TBL_EVENT_LINK"]
    _run_all(arcpy, [table._replace(global_id=False)])
    # A dry run tells it, and the lock it would need.
    arcpy.locked = {table.name}
    report = _run_all(arcpy, [table], dry_run=True)
    assert report.done == ["グローバル ID を足す"] and "グローバル ID" in report.failed[0]
    # Locked: told, and the rest goes on.
    report = _run_all(arcpy, [table])
    assert "グローバル ID を足せない（スキーマのロックが取れない）" in report.failed[0] and report.done == []
    arcpy.locked, arcpy.blank_global_ids = set(), {table.name: 2}
    report = _run_all(arcpy, [table])
    assert report.done == ["グローバル ID を足した"] and report.warnings == ["TBL_EVENT_LINK のグローバル ID が空の行 2 件"]
    assert _run_all(arcpy, [table]).done == []


def test_attachments_are_enabled_once_and_the_table_works_without_them(monkeypatch, capsys):
    arcpy = FakeArcpy("C:/gis/owner.sde")
    arcpy.SpatialReference = lambda code: ("sr", code)
    monkeypatch.setitem(sys.modules, "arcpy", arcpy)
    table = schema.BY_NAME["TBL_HANDOVER_MEMO"]._replace(attachments=True)
    monkeypatch.setattr(schema, "TABLES", (table,))
    monkeypatch.setitem(schema.BY_NAME, table.name, table)
    run = ["--workspace", arcpy.workspace, "--grant-view", "VIEWER", "--grant-edit", "EDITOR"]
    assert create_tables.main([*run, "--dry-run"]) == 0
    assert "添付を使えるようにする" in capsys.readouterr().out and arcpy.calls == []
    # A database that cannot: told, and the table, its fields and rights are there all the same.
    arcpy.no_attachments = True
    assert create_tables.main(run) == 0
    out = capsys.readouterr().out
    assert "TBL_HANDOVER_MEMO の添付を使えるようにできない（添付のほかは使える" in out and "添付を使えるようにした" not in out
    assert arcpy.tables[table.name]["grants"] == {"VIEWER": ("GRANT", "AS_IS"), "EDITOR": ("GRANT", "GRANT")}
    # In use: a dry run says so.
    arcpy.no_attachments, arcpy.locked = False, {table.name}
    assert _run_all(arcpy, [table], dry_run=True).failed == ["TBL_HANDOVER_MEMO: スキーマのロックが取れない（今実行すると足せない: 添付）"]
    assert "スキーマのロックが取れない。添付のほかは使える" in _run_all(arcpy, [table]).warnings[0]
    # The next run enables them, by the rows' global IDs, with the same rights on the files' own table.
    arcpy.locked = set()
    assert create_tables.main(run) == 0
    names = [c[0] for c in arcpy.calls]
    assert names.index("AddGlobalIDs") < names.index("EnableAttachments")
    assert arcpy.tables["TBL_HANDOVER_MEMO__ATTACH"]["grants"] == {"VIEWER": ("GRANT", "AS_IS"), "EDITOR": ("GRANT", "GRANT")}
    assert _run_all(arcpy, [table]).done == [] and [c[0] for c in arcpy.calls].count("EnableAttachments") == 1


def test_create_tables_adds_missing_fields_and_leaves_different_ones():
    arcpy = FakeArcpy("C:/gis/owner.sde")
    obs = schema.BY_NAME["TBL_OBSERVATION"]
    arcpy._create_fc(arcpy.workspace, obs.name, "POINT")
    arcpy._add_field(arcpy.workspace + "/" + obs.name, "OBS_ID", "TEXT", 64, "記録ID")
    arcpy._add_field(arcpy.workspace + "/" + obs.name, "NOTE", "TEXT", 255, "")        # 短い
    arcpy._add_field(arcpy.workspace + "/" + obs.name, "PRESENT", "DOUBLE", None, "在不在")  # 型が違う
    arcpy._add_field(arcpy.workspace + "/" + obs.name, "EXTRA", "TEXT", 10, "")        # 表にない
    arcpy.calls.clear()
    report = _run_all(arcpy, [obs])
    added = [c[2] for c in arcpy.calls if c[0] == "AddField"]
    assert "OBS_ID" not in added and "NOTE" not in added and "PRESENT" not in added
    assert set(added) == {f.name for f in schema.all_fields(obs)} - {"OBS_ID", "NOTE", "PRESENT"}
    assert ("AlterField", obs.name, "NOTE") in arcpy.calls
    assert any("NOTE" in w for w in report.warnings) and any("PRESENT" in w for w in report.warnings)
    assert "EXTRA" in {f.name for f in arcpy.tables[obs.name]["fields"]}


def test_create_tables_tells_a_double_whose_digits_are_too_few():
    """ArcGIS Pro 3.2〜3.6 の画面で作った Double（精度 7・スケール 1）などの列を、変えずに知らせる（ORA-01438、2026-12-24）。"""
    arcpy = FakeArcpy("C:/gis/owner.sde")
    obs = schema.BY_NAME["TBL_OBSERVATION"]
    _run_all(arcpy, [obs])
    fields = {f.name: f for f in arcpy.tables[obs.name]["fields"]}
    digits = {"PIXEL_X": (6, 2), "PIXEL_Y": (7, 1), "LENGTH_M": (38, 8), "WIDTH_M": (0, 0), "AI_SCORE": (9, 2)}  # 0: ファイル ジオデータベース
    for name, (precision, scale) in digits.items():
        fields[name].precision, fields[name].scale = precision, scale
    arcpy.calls.clear()
    for dry_run in (True, False):
        report = _run_all(arcpy, [obs], dry_run=dry_run)
        assert [w.split("。")[0] for w in report.warnings] == [
            "TBL_OBSERVATION.PIXEL_X の桁数が足りない: 精度 6・スケール 2（整数が 4 桁を超える値は保存できない）",
            "TBL_OBSERVATION.PIXEL_Y の桁数が足りない: 精度 7・スケール 1（整数が 6 桁を超える値は保存できない、小数は 1 桁に丸まる）"]
        assert arcpy.calls == []
    # Float で作った列は、型の違いと桁数の両方を言う。
    fields["PIXEL_X"].type = "Single"
    said = _run_all(arcpy, [obs]).warnings
    assert any("PIXEL_X は Single" in w for w in said) and any("PIXEL_X の桁数が足りない" in w for w in said)


def _old_observation_table(arcpy, missing=("BUILDING_ID",)):
    """前の版で作った観測記録の表（`missing` の属性がまだない）。"""
    obs = schema.BY_NAME["TBL_OBSERVATION"]
    _run_all(arcpy, [obs])
    table = arcpy.tables[obs.name]
    table["fields"] = [f for f in table["fields"] if f.name not in missing]
    table["indexes"] = [i for i in table["indexes"] if i.fields[0].name not in missing]
    arcpy.calls.clear()
    return obs


def test_a_locked_table_is_skipped_and_the_rest_go_on(capsys):
    arcpy = FakeArcpy("C:/gis/owner.sde")
    obs = _old_observation_table(arcpy)
    arcpy.locked.add(obs.name)
    alerts = schema.BY_NAME["TBL_ALERT_LOG"]
    report = _run_all(arcpy, [obs, alerts])
    assert "BUILDING_ID" not in {f.name for f in arcpy.tables[obs.name]["fields"]}
    assert set(arcpy.tables) == {obs.name, alerts.name}  # the next table is still made
    assert len(report.failed) == 1
    assert report.failed[0].startswith("TBL_OBSERVATION: 属性 BUILDING_ID を足せない（スキーマのロックが取れない）")
    assert "000464" in report.failed[0]
    arcpy.locked.clear()
    report = _run_all(arcpy, [obs, alerts])
    assert report.failed == [] and "BUILDING_ID" in {f.name for f in arcpy.tables[obs.name]["fields"]}
    assert ("AddIndex", obs.name, schema.index_name(obs.name, "BUILDING_ID")) in arcpy.calls


def test_an_index_that_cannot_be_made_is_reported():
    arcpy = FakeArcpy("C:/gis/owner.sde")
    obs = _old_observation_table(arcpy, missing=())
    table = arcpy.tables[obs.name]
    table["indexes"] = [i for i in table["indexes"] if i.fields[0].name != "BUILDING_ID"]

    def fail(*a, **kw):
        raise RuntimeError("ERROR 999999: Something unexpected caused the tool to fail.")
    arcpy.management.AddIndex = fail
    report = _run_all(arcpy, [obs])
    assert report.failed == ["TBL_OBSERVATION: インデックス BUILDING_ID を張れない: ERROR 999999: Something unexpected caused "
                             "the tool to fail."]


def test_dry_run_tells_a_table_whose_lock_cannot_be_got():
    arcpy = FakeArcpy("C:/gis/owner.sde")
    obs = _old_observation_table(arcpy)
    _run_all(arcpy, [schema.BY_NAME["TBL_ALERT_LOG"]])
    arcpy.locked.update({obs.name, "TBL_ALERT_LOG"})
    arcpy.calls.clear()
    report = _run_all(arcpy, [obs, schema.BY_NAME["TBL_ALERT_LOG"]], dry_run=True)
    # TBL_ALERT_LOG has nothing to add, so its lock does not matter.
    assert report.failed == ["TBL_OBSERVATION: スキーマのロックが取れない（今実行すると足せない: BUILDING_ID・インデックス BUILDING_ID）"]
    assert arcpy.calls == []


def test_main_lists_the_tables_it_could_not_change(monkeypatch, capsys):
    arcpy = FakeArcpy("C:/gis/owner.sde")
    arcpy.SpatialReference = lambda code: ("sr", code)
    monkeypatch.setitem(sys.modules, "arcpy", arcpy)
    obs = _old_observation_table(arcpy)
    arcpy.locked.add(obs.name)
    capsys.readouterr()
    code = create_tables.main(["--workspace", arcpy.workspace, "--tables", "TBL_OBSERVATION", "TBL_ALERT_LOG",
                               "--grant-edit", "EDITOR"])
    out = capsys.readouterr().out
    assert code == 1
    assert "変えられなかった表（1）:" in out and "TBL_OBSERVATION: 属性 BUILDING_ID を足せない" in out
    assert create_tables.LOCK_HINT in out
    assert arcpy.tables["TBL_ALERT_LOG"]["grants"] == {"EDITOR": ("GRANT", "GRANT")}
    assert arcpy.tables[obs.name]["grants"] == {}  # the locked table is left for the next run
    assert "新しい表" not in out  # the new table's rights went with --grant-edit
    arcpy.locked.clear()
    assert create_tables.main(["--workspace", arcpy.workspace, "--tables", "TBL_OBSERVATION"]) == 0
    assert "新しい表" not in capsys.readouterr().out
    # A new table without --grant-edit: only its owner may use it, told at the end (a dry run too).
    for more in (["--dry-run"], []):
        assert create_tables.main(["--workspace", arcpy.workspace, "--tables", "TBL_GROUND_STATION", *more]) == 0
        assert "新しい表 1 件には、データ所有者のほかに権限がない" in capsys.readouterr().out


def test_create_tables_warns_about_a_different_geometry():
    arcpy = FakeArcpy("C:/gis/owner.sde")
    arcpy._create_fc(arcpy.workspace, "TBL_EVENT", "POINT")
    report = _run_all(arcpy, [schema.BY_NAME["TBL_EVENT"]])
    assert any("形状" in w for w in report.warnings)
    assert arcpy.tables["TBL_EVENT"]["shape"] == "Point"


def test_dry_run_changes_nothing():
    arcpy = FakeArcpy("C:/gis/owner.sde")
    report = _run_all(arcpy, dry_run=True)
    assert arcpy.tables == {} and arcpy.calls == []
    assert len(report.done) > len(schema.TABLES)


def test_plan_tables_options():
    assert [t.name for t in create_tables.plan_tables(["TBL_OBSERVATION", "TBL_TAXONOMY"])] == ["TBL_OBSERVATION", "TBL_TAXONOMY"]
    names = [t.name for t in create_tables.plan_tables(skip=["TBL_IMAGE_CATALOG"])]
    assert "TBL_IMAGE_CATALOG" not in names and len(names) == len(schema.TABLES) - 1
    tables = {t.name: t for t in create_tables.plan_tables(geometry={"TBL_DETECTION": "point", "TBL_EVENT": "NONE"})}
    assert tables["TBL_DETECTION"].geometry == "POINT" and tables["TBL_EVENT"].geometry is None
    with pytest.raises(SystemExit):
        create_tables.plan_tables(["TBL_NOPE"])
    with pytest.raises(SystemExit):
        create_tables.plan_tables(geometry={"TBL_OBSERVATION": "POLYGON"})


def test_grant_gives_edit_only_on_writable_tables():
    arcpy = FakeArcpy("C:/gis/owner.sde")
    _run_all(arcpy)
    for name in ("TBL_OBSERVATION", "TBL_SATELLITE", "TBL_IMAGE_CATALOG"):
        create_tables.grant(arcpy, arcpy.workspace + "/" + name, schema.BY_NAME[name], ["VIEWER"], ["EDITOR"])
    assert arcpy.tables["TBL_OBSERVATION"]["grants"] == {"VIEWER": ("GRANT", "AS_IS"), "EDITOR": ("GRANT", "GRANT")}
    # The satellite tables are written by tools/satellite_editor.html.
    assert arcpy.tables["TBL_SATELLITE"]["grants"] == {"VIEWER": ("GRANT", "AS_IS"), "EDITOR": ("GRANT", "GRANT")}
    assert arcpy.tables["TBL_IMAGE_CATALOG"]["grants"] == {"VIEWER": ("GRANT", "AS_IS"), "EDITOR": ("GRANT", "AS_IS")}


def test_main_runs_with_the_stand_in(monkeypatch, tmp_path):
    arcpy = FakeArcpy(str(tmp_path / "test.gdb"))
    arcpy.SpatialReference = lambda code: ("sr", code)
    monkeypatch.setitem(sys.modules, "arcpy", arcpy)
    assert create_tables.main(["--workspace", arcpy.workspace, "--tables", "TBL_OBSERVATION", "--grant-edit", "X"]) == 0
    assert set(arcpy.tables) == {"TBL_OBSERVATION"}
    assert arcpy.tables["TBL_OBSERVATION"]["grants"] == {}  # ファイル ジオデータベースには付けない


# --- publish_service.py --------------------------------------------------------------------------------

SDDRAFT = """<?xml version="1.0" encoding="utf-8"?>
<SVCManifest xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:typens="http://www.esri.com/schemas/ArcGIS/3.0.0">
<Configurations><SVCConfiguration><Definition>
<ConfigurationProperties><PropertyArray>
<PropertySetProperty><Key>maxRecordCount</Key><Value>2000</Value></PropertySetProperty>
</PropertyArray></ConfigurationProperties>
<Extensions>
<SVCExtension><Enabled>false</Enabled><Info><PropertyArray>
<PropertySetProperty><Key>WebEnabled</Key><Value>true</Value></PropertySetProperty>
</PropertyArray></Info><TypeName>KmlServer</TypeName></SVCExtension>
<SVCExtension>
  <Enabled>false</Enabled>
  <Info><PropertyArray>
    <PropertySetProperty><Key>WebCapabilities</Key><Value>Query</Value></PropertySetProperty>
  </PropertyArray></Info>
  <Props><PropertyArray>
    <PropertySetProperty><Key>maxRecordCount</Key><Value>2000</Value></PropertySetProperty>
  </PropertyArray></Props>
  <TypeName>FeatureServer</TypeName>
</SVCExtension>
</Extensions></Definition></SVCConfiguration></Configurations></SVCManifest>"""


def _extension(xml, type_name):
    from xml.dom import minidom
    doc = minidom.parseString(xml.encode("utf-8"))
    for t in doc.getElementsByTagName("TypeName"):
        if t.firstChild.data == type_name:
            ext = t.parentNode
            props = {}
            for prop in ext.getElementsByTagName("PropertySetProperty"):
                props[prop.getElementsByTagName("Key")[0].firstChild.data] = prop.getElementsByTagName("Value")[0].firstChild.data
            return ext.getElementsByTagName("Enabled")[0].firstChild.data, props
    raise AssertionError(type_name)


def test_enable_feature_access():
    out = publish_service.enable_feature_access(SDDRAFT, max_records=5000)
    enabled, props = _extension(out, "FeatureServer")
    assert enabled == "true"
    assert props["WebCapabilities"] == publish_service.CAPABILITIES
    for cap in ("Query", "Create", "Update", "Delete", "Editing"):
        assert cap in props["WebCapabilities"].split(",")
    assert props["allowGeometryUpdates"] == "true" and props["maxRecordCount"] == "5000"
    assert _extension(out, "KmlServer")[0] == "false"
    assert "<Key>maxRecordCount</Key><Value>5000</Value>" in out.split("<Extensions>")[0]
    # 何度かけても同じ
    assert publish_service.enable_feature_access(out, max_records=5000) == publish_service.enable_feature_access(
        publish_service.enable_feature_access(out, max_records=5000), max_records=5000)
    with pytest.raises(ValueError):
        publish_service.enable_feature_access(SDDRAFT.replace("FeatureServer", "WmsServer"))


def test_layer_urls_and_config(tmp_path):
    service = {"layers": [{"id": 0, "name": "TBL_IMAGE_CATALOG"}, {"id": 7, "name": "MIKAGE.TBL_OBSERVATION"}],
               "tables": [{"id": 9, "name": "tbl_taxonomy"}, {"id": 30, "name": "Other"}]}
    urls, unknown = publish_service.layer_urls("https://g/server/rest/services/MIKAGE/FeatureServer/", service)
    assert urls == {"TBL_IMAGE_CATALOG": "https://g/server/rest/services/MIKAGE/FeatureServer/0",
                    "TBL_OBSERVATION": "https://g/server/rest/services/MIKAGE/FeatureServer/7",
                    "TBL_TAXONOMY": "https://g/server/rest/services/MIKAGE/FeatureServer/9"}
    assert unknown == ["Other"]
    path = tmp_path / "config.json"
    publish_service.write_config(str(path), urls)
    config, problems = parse_config_text(path.read_text(encoding="utf-8"))
    assert problems == []
    assert config.observation_stores[0].url.endswith("/7")
    assert config.image_catalogs[0].fields["source"] == ["COG_URL", "FILE_PATH"]


def test_the_readme_lists_the_indexes_the_script_makes():
    section = _section()
    part = section[section.index("\n### 推奨のインデックス\n"):]
    part = part[:part.index("\n### ", 1)]
    rows = re.findall(r"^\| `(TBL_[A-Z0-9_]+)` \| `([A-Z_]+)` \|", part, re.MULTILINE)
    assert len(rows) == len(set(rows))
    assert set(rows) == {(t.name, f) for t in schema.TABLES for f in t.indexes}


def test_named_area_ids_number_the_blanks_after_the_largest():
    import numbering
    from named_area_ids import NAMED_AREA
    from mikage.core.named_areas import DEFAULT_ID_DIGITS, DEFAULT_ID_PREFIX

    # The plugin's form and the script's are the same (NA-000123).
    assert (NAMED_AREA.prefix, NAMED_AREA.digits) == (DEFAULT_ID_PREFIX, DEFAULT_ID_DIGITS)
    plan, largest = numbering.plan_numbers([(3, None), (1, "NA-000101"), (2, " "), (4, "PORT-9"), (5, "na-7")], NAMED_AREA)
    assert plan == {2: "NA-000102", 3: "NA-000103"} and largest == 103
    assert numbering.plan_numbers([], NAMED_AREA) == ({}, 0)
    calc = numbering.calculation_rule(NAMED_AREA, "MIKAGE")
    assert "NextSequenceValue('MIKAGE.SEQ_NAMED_AREA_ID')" in calc and "'000000'" in calc and "return $feature.NAMED_AREA_ID" in calc
    unique = numbering.unique_rule(NAMED_AREA, "MIKAGE")
    assert "'MIKAGE.TBL_NAMED_AREA'" in unique and "UPPER(NAMED_AREA_ID) = UPPER(@id)" in unique
    # The names of what is already in the production geodatabase.
    assert (NAMED_AREA.sequence, NAMED_AREA.calc_rule, NAMED_AREA.unique_name) == (
        "SEQ_NAMED_AREA_ID", "MIKAGE_NAMED_AREA_ID", "MIKAGE_NAMED_AREA_ID_UNIQUE")
    assert numbering.number_problems([(1, "NA-1"), (2, "na-1"), (3, None)], NAMED_AREA) == ["管理番号が重なっている（直してからもう一度）: NA-1"]


def test_satellites_and_modes_are_numbered_once_each():
    """assign_ids.py: SAT_ID and MODE_ID (2026-12-25), a satellite's rows (one a mode) with one ID."""
    import assign_ids
    import numbering

    for spec in assign_ids.TABLES:
        table = schema.BY_NAME[spec.table]
        names = {f.name for f in table.fields}
        assert spec.field in names and set(spec.same) <= names
        if spec.field != "TICKET_NO":  # a ticket's number is for people; its row's id is MIKAGE's TICKET_ID
            assert schema.ROW_CODES[spec.table] == spec.field
        made = (spec.sequence, spec.calc_rule, *([spec.unique_name] if spec.unique and not spec.same else []))
        assert all(NAME.match(n) for n in made), made
    sat, mode = assign_ids.TABLES[:2]
    assert all(s.field in schema.BY_NAME[s.table].indexes for s in (sat, mode))
    # One form of number a table: a TEAM-000001 is never something else's.
    assert len({s.prefix for s in assign_ids.TABLES}) == len({s.field for s in assign_ids.TABLES}) == len(assign_ids.TABLES)
    assert "NA-" not in {s.prefix for s in assign_ids.TABLES}
    # (OBJECTID, SAT_ID, NORAD_ID, SAT_NAME): the same NORAD number, or without one the same name, is one satellite.
    rows = [(4, None, "33333", "C"), (1, None, "11111", "A"), (2, "", "11111", "A 広域"), (3, "SAT-000007", "22222", "B"),
            (5, None, "22222", "B"), (6, None, None, "TLE なし"), (7, None, " ", "TLE なし"), (8, None, None, None), (9, None, None, None)]
    plan, largest = numbering.plan_numbers(rows, sat)
    assert plan == {1: "SAT-000008", 2: "SAT-000008", 4: "SAT-000009", 5: "SAT-000007", 6: "SAT-000010", 7: "SAT-000010",
                    8: "SAT-000011", 9: "SAT-000012"} and largest == 12
    done = [(r[0], plan.get(r[0], r[1]), *r[2:]) for r in rows]
    assert numbering.plan_numbers(done, sat) == ({}, 12) and numbering.number_problems(done, sat) == []
    assert numbering.number_problems([(1, "SAT-1", "1", "A"), (2, "SAT-1", "2", "B"), (3, "SAT-2", "1", "A")], sat) == [
        "衛星 IDが重なっている（直してからもう一度）: SAT-1", "同じ衛星の行の衛星 IDが違う（どちらかにそろえる）: SAT-1・SAT-2"]
    assert numbering.plan_numbers([(1, None), (2, None)], mode)[0] == {1: "MODE-000001", 2: "MODE-000002"}


class _Numbers:
    """The little of ArcPy numbering.run uses, over one table."""

    def __init__(self, fields, rows):
        self.names, self.rows, self.calls = fields, rows, []
        self.sequences, self.rules, self.global_id = [], [], False
        self.da = SimpleNamespace(SearchCursor=self._search, UpdateCursor=self._update,
                                  ListDatabaseSequences=lambda _w: [SimpleNamespace(name=f"MIKAGE.{s}") for s in self.sequences])
        self.management = SimpleNamespace(CreateDatabaseSequence=self._sequence, AddGlobalIDs=self._ids, AddAttributeRule=self._rule)

    def Exists(self, _path):  # noqa: N802 (ArcPy's name)
        return True

    def ListFields(self, _path):  # noqa: N802
        return [SimpleNamespace(name=n) for n in self.names]

    def Describe(self, path):  # noqa: N802
        return SimpleNamespace(connectionProperties=SimpleNamespace(user="mikage"), hasGlobalID=self.global_id,
                               attributeRules=[SimpleNamespace(name=r) for r in self.rules])

    def _cursor(self, fields, write):
        numbers, at = self, [self.names.index(f) for f in fields]

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

            def __iter__(self):
                for self.now in numbers.rows:
                    yield [self.now[i] for i in at]

            def updateRow(self, values):  # noqa: N802
                assert write
                for i, v in zip(at, values):
                    self.now[i] = v

        return Cursor()

    def _search(self, _path, fields):
        return self._cursor(fields, False)

    def _update(self, _path, fields):
        return self._cursor(fields, True)

    def _sequence(self, _workspace, name, start, step):
        self.sequences.append(name)
        self.calls.append((name, start, step))

    def _ids(self, _path):
        self.global_id = True

    def _rule(self, _path, name, kind, *_a, **_k):
        self.rules.append(name)

    #: Who may do what (GRANTEE, name, privilege), and the statements that were not a question.
    grants, said = (), None

    def ArcSDESQLExecute(self, _workspace):  # noqa: N802
        def execute(statement):
            asked = re.fullmatch(r"SELECT DISTINCT GRANTEE FROM USER_TAB_PRIVS WHERE OWNER = USER AND TABLE_NAME = '(\w+)' "
                                 r"AND PRIVILEGE IN \((.+)\)", statement)
            if not asked:
                self.said = [*(self.said or []), statement]
                who = re.fullmatch(r'GRANT SELECT ON (\w+) TO "?([^"]+)"?', statement)
                self.grants = [*self.grants, (who.group(2), who.group(1), "SELECT")]
                return True
            found = sorted({g for g, name, kind in self.grants if name == asked.group(1) and f"'{kind}'" in asked.group(2)})
            # As ArcPy answers: rows, one value by itself, True for none.
            return [[g] for g in found] if len(found) > 1 else found[0] if found else True
        return SimpleNamespace(execute=execute)


def test_numbering_run_fills_and_makes_the_rules_once(capsys):
    import assign_ids
    import numbering

    sat = assign_ids.TABLES[0]
    arcpy = _Numbers(["OBJECTID", "SAT_ID", "NORAD_ID", "SAT_NAME"], [[1, None, "11111", "A"], [2, None, None, "B"]])
    numbering.run(arcpy, "C:/gis/owner.sde", sat, dry_run=True)
    assert [r[1] for r in arcpy.rows] == [None, None] and arcpy.sequences == arcpy.rules == []
    numbering.run(arcpy, "C:/gis/owner.sde", sat)
    assert [r[1] for r in arcpy.rows] == ["SAT-000001", "SAT-000002"]
    assert arcpy.calls == [("SEQ_SAT_ID", 3, 1)] and arcpy.global_id
    assert arcpy.rules == ["MIKAGE_SAT_ID"]  # a satellite may be in several rows: no rule against the same ID
    numbering.run(arcpy, "C:/gis/owner.sde", sat)
    assert arcpy.calls == [("SEQ_SAT_ID", 3, 1)] and arcpy.rules == ["MIKAGE_SAT_ID"]
    with pytest.raises(SystemExit, match="MODE_ID の列がない"):
        numbering.run(arcpy, "C:/gis/owner.sde", assign_ids.TABLES[1])
    # A ledger refuses the same ID twice; a log (many rows, its numbers never typed) is not looked through on each row added.
    for table, rules in (("TBL_REQUEST_GROUP", ["MIKAGE_TEAM_ID", "MIKAGE_TEAM_ID_UNIQUE"]), ("TBL_REQUEST_HISTORY", ["MIKAGE_HISTORY_ID"])):
        spec = next(s for s in assign_ids.TABLES if s.table == table)
        arcpy = _Numbers(["OBJECTID", spec.field], [[1, None]])
        numbering.run(arcpy, "C:/gis/owner.sde", spec)
        assert arcpy.rules == rules
    capsys.readouterr()


def test_whoever_writes_the_table_may_take_the_next_number(capsys):
    """The rule asks the sequence as whoever writes (the service's user): Oracle wants SELECT on another user's sequence."""
    import assign_ids
    import numbering

    history = next(s for s in assign_ids.TABLES if s.table == "TBL_REQUEST_HISTORY")
    arcpy = _Numbers(["OBJECTID", history.field], [[1, None]])
    arcpy.grants = [("MIKAGE_EDITOR", "TBL_REQUEST_HISTORY", "INSERT"), ("MIKAGE_EDITOR", "TBL_REQUEST_HISTORY", "UPDATE"),
                    ("gis web", "TBL_REQUEST_HISTORY", "UPDATE"), ("MIKAGE_VIEWER", "TBL_REQUEST_HISTORY", "SELECT"),
                    ("OTHER", "TBL_REQUEST_GROUP", "INSERT")]
    numbering.run(arcpy, "C:/gis/owner.sde", history, dry_run=True)
    assert "シーケンス SEQ_HISTORY_ID を使う権限: MIKAGE_EDITOR" in capsys.readouterr().out and arcpy.said is None
    numbering.run(arcpy, "C:/gis/owner.sde", history)
    said = ["GRANT SELECT ON SEQ_HISTORY_ID TO MIKAGE_EDITOR", 'GRANT SELECT ON SEQ_HISTORY_ID TO "gis web"']
    assert arcpy.said == said
    numbering.run(arcpy, "C:/gis/owner.sde", history)
    assert arcpy.said == said  # once
    # Only the owner writes: nothing to give. A database that will not say: told what to run, the numbers and the rules are made.
    capsys.readouterr()
    arcpy = _Numbers(["OBJECTID", history.field], [[1, None]])
    numbering.run(arcpy, "C:/gis/owner.sde", history)
    assert arcpy.said is None and "権限" not in capsys.readouterr().out
    arcpy = _Numbers(["OBJECTID", history.field], [[1, None]])
    arcpy.ArcSDESQLExecute = lambda _w: SimpleNamespace(execute=lambda _s: False)
    numbering.run(arcpy, "C:/gis/owner.sde", history)
    out = capsys.readouterr().out
    assert "GRANT SELECT ON SEQ_HISTORY_ID TO 〈公開に使うユーザー〉" in out and arcpy.rules == ["MIKAGE_HISTORY_ID"]


def test_the_script_links_what_the_plugin_links():
    """assign_ids.LINKS: the same tables and columns core/config_links.py reads and writes the IDs of."""
    import assign_ids
    from mikage.core import config_links
    from mikage.core.config import parse_config

    config, problems = parse_config(schema.plugin_config({t.name: f"https://g/FeatureServer/{i}" for i, t in enumerate(schema.TABLES)}))
    assert problems == []
    plugin = {(x.url.rsplit("/", 1)[1], x.id, x.names, x.to.url.rsplit("/", 1)[1], x.to.id, x.to.names)
              for x in config_links.links_of(config) if not x.inside}
    assert {(x.id, x.written, x.many, x.typed) for x in config_links.links_of(config) if not x.inside} == {
        (k.field, k.log, k.many, k.typed) for k in assign_ids.LINKS}
    number = {t.name: str(i) for i, t in enumerate(schema.TABLES)}
    assert plugin == {(number[k.table], k.field, k.names, number[k.to.numbered.table], k.to.numbered.field, k.to.names)
                      for k in assign_ids.LINKS}


def test_the_ids_beside_names_are_filled(capsys):
    import assign_ids
    import linking

    class Tables:
        """Several of _Numbers's tables by name."""
        def __init__(self, **tables):
            self.tables = tables
            self.da = SimpleNamespace(SearchCursor=self._open("SearchCursor"), UpdateCursor=self._open("UpdateCursor"))

        def _open(self, kind):
            def cursor(path, fields, where=None):
                table = self.tables[path.rsplit("\\", 1)[1]]
                rows = table.rows
                if where:
                    at = table.names.index(where.split(" ")[0])
                    table = _Numbers(table.names, [r for r in rows if r[at] is None])
                return getattr(table.da, kind)(path, fields)
            return cursor

        def Exists(self, path):  # noqa: N802 (ArcPy's name)
            return path.rsplit("\\", 1)[1] in self.tables

        def ListFields(self, path):  # noqa: N802
            return self.tables[path.rsplit("\\", 1)[1]].ListFields(path)

    teams = _Numbers(["OBJECTID", "TEAM_ID", "GROUP_NAME"], [[1, None, "第1班"], [2, "TEAM-000005", "第2班"], [3, None, "Team A"], [4, None, "team a "]])
    requests = _Numbers(["OBJECTID", "TEAM_ID", "REQUEST_GROUP"], [
        [1, None, " 第1班"], [2, None, "旧第2班"], [3, None, "team a"], [4, None, None], [5, "TEAM-000009", "第1班"], [6, None, "旧第2班"]])
    arcpy = Tables(TBL_REQUEST_GROUP=teams, TBL_IMAGING_REQUEST=requests)
    links = [k for k in assign_ids.LINKS if k.table in ("TBL_IMAGING_REQUEST", "TBL_USERS")]
    linking.run(arcpy, "C:/gis/owner.sde", links, {}, dry_run=True)
    said = capsys.readouterr().out
    # Before the teams have numbers: what they will get. Nothing guessed for a name nobody has, or two teams have.
    assert "TBL_IMAGING_REQUEST の REQUEST_GROUP → TEAM_ID: 1 件" in said and "チームの表にない名前: 「旧第2班」2 件" in said
    assert "同じ名前のチームが 2 つ以上: 「team a」1 件" in said and "TBL_USERS: 表か PRIMARY_TEAM_ID の列がない" in said
    assert [r[1] for r in requests.rows] == [None, None, None, None, "TEAM-000009", None]
    parser = argparse.ArgumentParser()
    old = assign_ids.old_names_of([["チーム", "旧第2班=第2班"]], parser)
    linking.run(arcpy, "C:/gis/owner.sde", links, old)
    assert [r[1] for r in requests.rows] == ["TEAM-000006", "TEAM-000005", None, None, "TEAM-000009", "TEAM-000005"]
    for wrong in (["地上局", "a=b"], ["チーム", "a"], ["チーム", "a="]):
        with pytest.raises(SystemExit):
            assign_ids.old_names_of([wrong], parser)
    capsys.readouterr()


def test_which_ids_go_beside_the_names():
    import assign_ids
    from linking import Named, Pointing, ids_by_name, plan_links
    from numbering import Numbered

    to = Named(Numbered("T", "ID", "X-", title="ID", row="もの"), ("NAME",))
    ids, twice = ids_by_name([(1, "X-000001", "A"), (2, "X-000002", "B"), (3, "X-000003", "C"), (4, "X-000004", "c")], to)

    def plan(rows, **kind):
        out, *told = plan_links(rows, ids, twice, {("前の a",): ("a",)}, Pointing("P", "ID", ("NAME",), to, **kind))
        return out, *(dict(t) for t in told)

    # The name was changed in ArcGIS Pro and the ID left: told (a log's name is of its time; a row of no team any more is let be).
    rows = [(1, "X-000001", "b"), (2, "X-000001", "a "), (3, "X-000009", "Z"), (4, None, "前の A"), (5, None, "*")]
    assert plan(rows) == ({4: "X-000001"}, {}, {}, {"b（X-000001）": 1})
    assert plan(rows, log=True) == ({4: "X-000001"}, {}, {}, {})
    # Only ever changed there: the ID follows the name.
    assert plan(rows, typed=True) == ({1: "X-000002", 4: "X-000001"}, {}, {}, {})
    # A list: the IDs in the names' order, when all are known.
    rows = [(1, None, "B、 前の A"), (2, None, "A, なし, c"), (3, "X-000001, X-000002", "a, b"), (4, "X-000002", "A")]
    assert plan(rows, many=True) == ({1: "X-000002, X-000001"}, {"なし": 1}, {"c": 1}, {"A（X-000002）": 1})
    # Two names (a quota's sensor and mode): one thing, and never given by --old-name.
    quota = next(k for k in assign_ids.LINKS if k.table == "TBL_QUOTA_SHARE" and k.field == "QUOTA_ID")
    ids2, twice2 = ids_by_name([(1, "QUOTA-000001", "SAR-Y", None), (2, None, "SAR-Y", "広域")], quota.to)
    assert plan_links([(1, None, "sar-y", "広域"), (2, None, "SAR-Y", ""), (3, None, "OPT", None)], ids2, twice2, {}, quota)[:2] == (
        {1: "QUOTA-000002", 2: "QUOTA-000001"}, {"OPT": 1})
    with pytest.raises(SystemExit):
        assign_ids.old_names_of([["年間撮像上限", "a=b"]], argparse.ArgumentParser())
    # A satellite: its letters and digits; one with a row for each of its modes (one NORAD number) is one, before it has its ID too.
    outage = next(k for k in assign_ids.LINKS if k.table == "TBL_SATELLITE_OUTAGE")
    satellites = [(1, None, "K3A", "40536"), (2, None, "K3A-IR", "40536"), (3, None, "WorldView-3", "40115"), (4, None, "WV-1", ""), (5, None, "WV1", "")]
    ids3, twice3 = ids_by_name([(*r, r[2]) for r in satellites], outage.to)
    rows = [(1, None, "k3a ir"), (2, None, "WORLDVIEW3"), (3, None, "WV1"), (4, None, "OPT-X"), (5, None, None), (6, "SAT-000001", "K3A"), (7, "SAT-000001", "WorldView-3")]
    old = assign_ids.old_names_of([["衛星", "OPT X=WorldView-3"]], argparse.ArgumentParser())["TBL_SATELLITE"]
    assert [dict(x) for x in plan_links(rows, ids3, twice3, {}, outage)] == [
        {1: "SAT-000001", 2: "SAT-000002"}, {"OPT-X": 1}, {"WV1": 1}, {"WorldView-3（SAT-000001）": 1}]
    assert plan_links(rows, ids3, twice3, old, outage)[0][4] == "SAT-000002"


def test_export_schema_gives_every_table_and_the_plugin_values(tmp_path):
    """mikage-analysis（統合データ分析、別のリポジトリ）が取り込む表の定義（export_schema.py）。"""
    import json

    import export_schema
    from mikage.core import events, organizations, reference_info, sign_in

    out = tmp_path / "schema.json"
    assert export_schema.main([str(out)]) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["format"] == export_schema.FORMAT
    assert list(data["tables"]) == [t.name for t in schema.TABLES]
    for t in schema.TABLES:
        d = data["tables"][t.name]
        assert [(f["name"], f["type"], f["role"]) for f in d["fields"]] == [(f.name, f.type, f.role) for f in t.fields]
        assert d["editTracking"] == (len(schema.all_fields(t)) > len(t.fields))
    assert [f["name"] for f in data["editTrackingFields"]] == [f.name for f in schema.EDIT_FIELDS]
    assert data["itemTypes"] == {"TBL_ORG_LINK": list(organizations.ITEM_TYPES), "TBL_EVENT_LINK": list(events.TYPES),
                                 "TBL_REFERENCE_LINK": list(reference_info.ITEM_TYPES)}
    assert dict(data["signInMethods"]) == sign_in.METHODS
    # ビューのもとの表（影響範囲の確認）: どのビューも、表の定義か先に作るビューから
    views = data["views"]
    with open(export_schema.VIEWS_SQL, encoding="utf-8") as f:
        assert list(views) == re.findall(r"CREATE OR REPLACE VIEW (VW_\w+)", f.read())
    assert views["VW_PLAN_SHOT"] == ["TBL_REQUEST_HISTORY", "TBL_REQUEST_SHOT"]
    for i, (name, read) in enumerate(views.items()):
        assert read and set(read) <= set(data["tables"]) | set(list(views)[:i]), name
