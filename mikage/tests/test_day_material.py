"""
日次の計算の Web ツール (2026-12-20): the day's calculation of 「撮像計画ファイル出力」 split into the
reading (the material: core/request/day_material.py) and the calculation on it (core/request/day_tool.py,
run by ArcGIS Enterprise's web tool). Worked out from the material, the day is MIKAGE's own: the same
cards, the same files, the same rows (on the 練習モード's sample data, asked in this process).
"""
import copy
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import types
from datetime import timedelta

import pytest

from mikage.core import time_display, time_zone
from mikage.core.plan.api import set_kinds
from mikage.core.request import day_material as dm
from mikage.core.request import day_tool
from mikage.core.request.day_files import Writing, day_text, fit_day, frozen, gather_day, rows_of, save_written, write_files, prepare
from mikage.core.request.day_sample import open_sample, sample_inputs
from mikage.core.request.day_view import apply_change, view_of
from mikage.core.request.export import render
from mikage.core.request.model import day_bounds, jst_day

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
#: 2026-12-20 01:00 UTC (10:00 JST): the sample's satellites and requests are made for this moment.
NOW = 1_797_728_400_000
FORECAST = {"url": "https://forecast.invalid/v1/forecast"}


@pytest.fixture
def settings_restored():
    yield
    time_zone.set_rules([])
    set_kinds(None)
    time_display.choose("jst")


@pytest.fixture
def sample(tmp_path, settings_restored):
    s = open_sample(str(tmp_path / "sample"), NOW)
    dm.settings_of({"settings": s.settings}, use=True)
    return s


def fake_fetch(asked):
    """A cloud forecast service (Open-Meteo's answer): 40 % every hour, 90 % from noon (UTC) of the second day."""
    def fetch(url):
        asked.append(url)
        from urllib.parse import parse_qs, urlsplit

        q = parse_qs(urlsplit(url).query)
        n = len(q["latitude"][0].split(","))
        start = (NOW // 86_400_000) * 86_400
        times = [start + h * 3600 for h in range(24 * 4)]
        cover = [40 if h < 36 else 90 for h in range(24 * 4)]
        entries = [{"hourly": {"time": times, "cloud_cover": cover}} for _ in range(n)]
        return json.dumps(entries if n > 1 else entries[0]).encode("utf-8")
    return fetch


def local_day(s, day, fetch=None, settings=None, target=None, now=NOW):
    """MIKAGE's own 「計算」 (gather_day with the orbits, fit_day) of the sample: (plan, view, gathered)."""
    x = sample_inputs(s)
    config = s.config if settings is None else dm.settings_of({"settings": settings}, use=True)
    forecast = config.cloud_forecast
    g = gather_day(x.repo, x.systems, x.sats, day, now, forecast=forecast, fetch=fetch, read_outages=x.read_outages,
                   satellite_names=lambda client, cancelled: x.names, catalog=x.catalog)
    plan = fit_day(g, day, x.systems, x.repo.store.look_ahead_days, target)
    return plan, view_of(plan, x.repo.store.label, day_text(plan, g.notes, not plan.systems), [], now), g


def material_of(s, day, fetch=None, settings=None, target=None, now=NOW):
    x = sample_inputs(s)
    settings = settings or s.settings
    config = dm.settings_of({"settings": settings}, use=True)
    return dm.read_material(x.repo, x.systems, x.sats, day, now, settings=settings, target=target, forecast=config.cloud_forecast,
                            fetch=fetch, read_outages=x.read_outages, satellite_names=lambda client, cancelled: x.names,
                            catalog=x.catalog).material


def through_zip(material):
    """The material as the web tool gets it (packed, uploaded, unpacked)."""
    back, stamp = dm.unpack(dm.pack(material))
    assert stamp == dm.stamp(dm.material_text(material))
    return back, stamp


def write_day(s, plan, run):
    """Writes a day's files and rows as the dock does (the history then holds the day's rows and shots)."""
    x = sample_inputs(s)
    plan = frozen(plan)
    files = render(plan.candidates, plan.systems, plan.day, run, None)
    ready = prepare(plan, run, files, s_folder(s))
    writing = write_files(plan, ready)
    rows = rows_of(plan, run, writing, x.repo)
    save_written(x.repo, plan, run, rows, writing, False, 0)
    return rows


def s_folder(s):
    folder = os.path.join(os.path.dirname(s.service.store.path), "out")
    os.makedirs(folder, exist_ok=True)
    return folder


def without_ids(rows):
    """Rows as compared: a run's ids are new each time (uuid)."""
    out = copy.deepcopy(rows)
    out.pop("runId", None)
    shots = {}
    for r in out["history"]:
        r.pop("run_id", None)
        if r.get("shot_id"):
            r["shot_id"] = shots.setdefault(r["shot_id"], f"shot{len(shots)}")
    for r in out["shots"]:
        r.pop("run_id", None)
        r["shot_id"] = shots.setdefault(r["shot_id"], f"shot{len(shots)}")
    return out


def test_the_material_works_the_day_out_as_mikage(sample):
    day = jst_day(NOW) + timedelta(days=1)
    plan, view, _ = local_day(sample, day)
    material, stamp = through_zip(material_of(sample, day))
    assert material["kind"] == "mikage-daily-material" and material["version"] == 1 and material["day"] == day.isoformat()
    result = day_tool.compute(material, material_stamp=stamp)
    assert result["kind"] == "mikage-daily-result" and result["material"] == stamp and result["misses"] == []
    assert result["view"] == view
    assert [c["result"] for c in view["cards"]].count("採用") >= 2, view["text"]
    assert len(view["stamp"]) == 16


def test_the_files_and_rows_are_mikages(sample):
    day = jst_day(NOW) + timedelta(days=1)
    plan, _, _ = local_day(sample, day)
    run = float(NOW + 60_000)
    x = sample_inputs(sample)
    mine = frozen(plan)
    files = render(mine.candidates, mine.systems, mine.day, run, None)
    rows = rows_of(mine, run, Writing([], files, {}, []), x.repo)
    material, _ = through_zip(material_of(sample, day))
    got = day_tool.compute(material, write={"run": run})["write"]
    assert [day_tool.written_json(w) for w in files] == got["files"]
    assert without_ids(day_tool.rows_json(rows)) == without_ids(got["rows"])
    assert got["failures"] == {} and got["run"] == run
    # Read back by MIKAGE, as it saves them.
    back = day_tool.rows_of_json(got["rows"])
    assert [r.request_id for r in back.rows] == [r.request_id for r in rows.rows]
    assert [day_tool.written_of(f, x.systems).file_name for f in got["files"]] == [w.file_name for w in files]
    # A file MIKAGE could not write: its requests 見送り with the reason (as the dock).
    failed = got["files"][0]["fileName"]
    again = day_tool.compute(material, write={"run": run, "failed": {failed: "ディスクがいっぱい"}})["write"]
    system = got["files"][0]["system"]
    done = [w for w in files if w.file_name != failed]
    local = rows_of(mine, run, Writing([], done, {system: "ディスクがいっぱい"}, []), x.repo)
    assert without_ids(day_tool.rows_json(local)) == without_ids(again["rows"])
    assert again["failures"] == {system: "ディスクがいっぱい"}
    assert any(r["result"] != "採用" and "ディスクがいっぱい" in r["reason"] for r in again["rows"]["history"])


def test_a_day_after_another_with_outages_and_forecasts(sample):
    """The history and shots of the day before, an outage, the cloud forecast: read and worked out as MIKAGE does."""
    today = jst_day(NOW)
    before = day_bounds(today)[0] - 3_600_000.0
    plan, _, _ = local_day(sample, today, now=before)
    write_day(sample, plan, before)
    outages = sample.config.satellite_outages
    sample.client.apply_edits(outages.url if hasattr(outages, "url") else outages, adds=[{"attributes": {
        "OUTAGE_ID": "OUT-1", "SAT_NAME": "OPT-X1", "OUTAGE_REASON": "姿勢制御の不具合", "START_TIME": NOW - 3_600_000,
        "STOP_IMAGING": 1}}])
    settings = {**sample.settings, "cloudForecast": FORECAST}
    day = today + timedelta(days=1)
    asked = []
    plan, view, g = local_day(sample, day, fake_fetch(asked), settings)
    assert g.history and g.outages and g.forecasts, (len(g.history), g.outages, g.forecasts)
    material, _ = through_zip(material_of(sample, day, fake_fetch(asked), settings))
    assert material["outages"][0]["satellite"] == "OPT-X1" and material["forecast"]["series"]
    result = day_tool.compute(material)
    assert result["misses"] == []
    assert result["view"] == view
    # The forecast is not asked again (the web tool asks nothing).
    n = len(asked)
    day_tool.compute(material)
    assert len(asked) == n


def test_the_hands_changes_in_their_order(sample):
    day = jst_day(NOW) + timedelta(days=1)
    plan, view, g = local_day(sample, day)
    keys = [c["key"] for c in view["cards"]]
    changes = [{"op": "hold", "keys": [keys[0]]}, {"op": "move", "keys": [keys[-1]], "before": keys[0]},
               {"op": "system", "system": "MOCK-OPT"}, {"op": "take", "keys": [keys[0]]}]
    for body in changes:
        apply_change(plan, body)
    mine = view_of(plan, view["store"], day_text(plan, g.notes, not plan.systems), [], NOW)
    material, _ = through_zip(material_of(sample, day))
    got = day_tool.compute(material, changes)["view"]
    assert got == mine
    assert got["target"] == "MOCK-OPT" and got["stamp"] != view["stamp"]
    with pytest.raises(day_tool.DailyError, match="手の変更（1 番目）"):
        day_tool.compute(material, [{"op": "take", "keys": ["ない候補"]}])


def test_a_read_the_material_lacks_is_said(sample):
    day = jst_day(NOW) + timedelta(days=1)
    material = material_of(sample, day)
    quotas = sample.config.request_stores[0].quotas
    material["reads"]["answers"] = [a for a in material["reads"]["answers"] if a["url"] != quotas]
    result = day_tool.compute(material)
    assert result["misses"] and "年間撮像上限は読み込み不可" in result["view"]["text"]
    ledger = sample.config.request_stores[0].url
    material["reads"]["answers"] = [a for a in material["reads"]["answers"] if a["url"] != ledger]
    with pytest.raises(dm.Missing):
        day_tool.compute(material)


def test_the_reading_never_writes_and_the_replay_neither(sample):
    rec = dm.Recorder(sample.client)
    with pytest.raises(dm.EsriError, match="書き込まない"):
        rec.apply_edits("https://x.invalid/arcgis/rest/services/A/FeatureServer/0", adds=[{}])
    with pytest.raises(dm.EsriError, match="書き込まない"):
        rec.ask("https://x.invalid/arcgis/rest/services/A/FeatureServer/0/applyEdits", {})
    with pytest.raises(dm.EsriError, match="書き込まない"):
        dm.Replay({}).ask("https://x.invalid/arcgis/rest/services/A/FeatureServer/0/deleteFeatures", {})


def test_keys_ignore_spacing_and_order():
    a = dm.query_key("https://h/s/0/", "A = 1  AND  B = 'x  y'", "B, A", True, {"geometry": '{"x": 1, "y": 2}', "f": "json"})
    b = dm.query_key("https://h/s/0", " A = 1 AND B = 'x  y' ", "A,B", True, {"geometry": '{"y":2,"x":1}'})
    assert a == b
    assert a != dm.query_key("https://h/s/0", "A = 1 AND B = 'x y'", "A,B", True, {"geometry": '{"y":2,"x":1}'})
    assert dm.ask_key("https://h/s/0/query", {"where": "A=1", "token": "t"}) == dm.ask_key("https://h/s/0/query/", {"where": "A=1"})


def test_materials_refused(tmp_path):
    with pytest.raises(dm.MaterialError, match="材料ではない"):
        dm.check({"kind": "x"})
    with pytest.raises(dm.MaterialError, match="版 9"):
        dm.check({"kind": dm.KIND, "version": 9})
    with pytest.raises(dm.MaterialError, match="settings なし"):
        dm.check({"kind": dm.KIND, "version": 1, "day": "2026-12-21", "now": 0, "reads": {}})
    with pytest.raises(dm.MaterialError, match="material.json なし"):
        import io
        import zipfile

        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr("other.json", "{}")
        dm.unpack(b.getvalue())
    path = tmp_path / "m.json"
    path.write_text("{}", encoding="utf-8")
    with pytest.raises(dm.MaterialError):
        day_tool.serve(str(path))
    with pytest.raises(dm.MaterialError, match="材料の形が違う"):
        dm.check({"kind": dm.KIND, "version": 1, "day": "2026-12-21", "now": 0, "store": "", "settings": {}, "satellites": [{}],
                  "outages": [], "forecast": {"asked": False}, "reads": {"layers": [], "answers": []}})


def test_the_material_follows_its_schema(sample):
    """What MIKAGE makes is what the schema (the page's contract) says."""
    from mikage.core.json_schema import validate

    material = material_of(sample, jst_day(NOW) + timedelta(days=1))
    assert validate(material, dm.material_schema()) == []
    with open(dm.SCHEMA_FILE, encoding="utf-8") as f:
        assert json.load(f)["properties"]["version"]["const"] == dm.VERSION


def test_serve_takes_json_text(sample, tmp_path):
    day = jst_day(NOW) + timedelta(days=1)
    material = material_of(sample, day)
    path = tmp_path / "material.zip"
    path.write_bytes(dm.pack(material))
    keys = [c["key"] for c in day_tool.compute(material)["view"]["cards"]]
    text = day_tool.serve(str(path), json.dumps([{"op": "hold", "keys": keys[:1]}]), json.dumps({"run": NOW}))
    out = json.loads(text)
    assert out["view"]["cards"] and out["write"]["files"] and out["material"] == dm.stamp(dm.material_text(material))
    with pytest.raises(day_tool.DailyError, match="手の変更が JSON でない"):
        day_tool.serve(str(path), "[{")
    with pytest.raises(day_tool.DailyError, match="書き出しの時刻"):
        day_tool.serve(str(path), "", "{}")


# ---- the web tool's files ----------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def toolbox(tmp_path_factory):
    folder = str(tmp_path_factory.mktemp("daily_tool"))
    day_tool.write_toolbox(folder)
    return folder


def _python():
    """ArcGIS Enterprise 11.3's Python is 3.11: that one when it is here with NumPy, else this one."""
    for exe in ("python3.11",):
        path = shutil.which(exe)
        if path and subprocess.run([path, "-c", "import numpy"], capture_output=True).returncode == 0:
            return path
    return sys.executable


def test_the_packed_tool_answers_as_mikage(sample, toolbox, tmp_path):
    day = jst_day(NOW) + timedelta(days=1)
    material = material_of(sample, day)
    path = tmp_path / "material.zip"
    path.write_bytes(dm.pack(material))
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import mikage_daily; "
            "sys.stdout.write(mikage_daily.serve(sys.argv[2], '', ''))")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH",)}
    env["TMPDIR"] = str(tmp_path)
    done = subprocess.run([_python(), "-E", "-P", "-c", code, toolbox, str(path)], capture_output=True, text=True, env=env, cwd=str(tmp_path),
                          timeout=300)
    assert done.returncode == 0, done.stderr[-3000:]
    got = json.loads(done.stdout)
    assert got["view"] == day_tool.compute(material)["view"]
    # Unpacked once (its user site-packages hold NumPy, as ArcGIS Server's Python; no repository on its path).
    assert [n for n in os.listdir(tmp_path) if n.startswith("mikage_daily_")]
    refused = subprocess.run([_python(), "-E", "-P", "-c", code, toolbox, str(tmp_path / "nothing.zip")], capture_output=True, text=True,
                             env=env, cwd=str(tmp_path), timeout=300)
    assert refused.returncode != 0


class _Parameter:
    def __init__(self, displayName, name, datatype, parameterType, direction):
        self.displayName, self.name, self.datatype, self.parameterType, self.direction = displayName, name, datatype, parameterType, direction
        self.filter = types.SimpleNamespace(list=[])
        self.value = None
        self.valueAsText = None


def _fake_arcpy(messages):
    class ExecuteError(Exception):
        pass

    return types.SimpleNamespace(Parameter=_Parameter, AddMessage=messages.append, AddError=messages.append, ExecuteError=ExecuteError)


def test_the_toolbox_runs_with_arcpy(sample, toolbox, tmp_path, monkeypatch):
    messages = []
    monkeypatch.setitem(sys.modules, "arcpy", _fake_arcpy(messages))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(sys, "path", list(sys.path))
    for name in [n for n in sys.modules if n == "mikage_daily"]:
        monkeypatch.delitem(sys.modules, name)
    loader = importlib.machinery.SourceFileLoader("mikage_daily_pyt", os.path.join(toolbox, "MikageDaily.pyt"))
    spec = importlib.util.spec_from_loader("mikage_daily_pyt", loader)
    pyt = importlib.util.module_from_spec(spec)
    loader.exec_module(pyt)
    box = pyt.Toolbox()
    tool = box.tools[0]()
    params = tool.getParameterInfo()
    assert [p.name for p in params] == ["material", "changes", "write", "result"]
    assert [p.datatype for p in params] == ["DEFile", "GPString", "GPString", "GPString"]
    assert params[3].parameterType == "Derived" and params[3].direction == "Output"
    material = material_of(sample, jst_day(NOW) + timedelta(days=1))
    path = tmp_path / "material.zip"
    path.write_bytes(dm.pack(material))
    params[0].valueAsText = str(path)
    tool.execute(params, None)
    assert json.loads(params[3].value)["kind"] == "mikage-daily-result"
    params[1].valueAsText = "[{"
    with pytest.raises(Exception, match="JSON でない"):
        tool.execute(params, None)
    assert any("エラー" in m for m in messages)


def _strings(path):
    import ast

    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    inside = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
    return {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in inside}


@pytest.mark.parametrize("name", ["MikageDaily.pyt", "mikage_daily.py"])
def test_the_web_tool_names_no_data(toolbox, name):
    """As the SAR simulation's (test_sar_sim.py): ArcGIS Pro takes a string naming data as data to copy and rewrite."""
    found = []
    for text in _strings(os.path.join(toolbox, name)):
        if not text.strip() or len(text) > 200:
            continue
        if not any(c.isspace() for c in text) and ("/" in text or "\\" in text or ".." in text):
            found.append(text)
        elif any(os.path.exists(os.path.join(base, text)) for base in (toolbox, REPO)):
            found.append(text)
    assert found == []


def test_the_packed_core_is_the_same_for_the_same_mikage():
    assert day_tool.packed_core() == day_tool.packed_core()
    files = day_tool.toolbox_files()
    assert set(files) == {"MikageDaily.pyt", "mikage_daily.py"}


def test_a_day_begun_leaves_out_the_passes_gone_by(sample):
    """撮像時刻を超過 (2026-12-28): at noon what went out at midnight for the morning's pass stays, on both sides alike."""
    today = jst_day(NOW)
    first = day_bounds(today)[0]
    noon = first + 12 * 3_600_000.0
    # Nothing handed out: the morning's (10:00) are held back.
    plan, view, _ = local_day(sample, today, now=noon)
    assert {c.reason for c in plan.candidates if c.result != "採用"} == {"撮像時刻を超過", "撮像機会なし"}
    material, _ = through_zip(material_of(sample, today, now=noon))
    result = day_tool.compute(material, (), {"run": noon})
    assert result["view"] == view and result["misses"] == [] and result["write"]["files"] == [] and result["write"]["taken"] == 0
    # Written at midnight, and worked out again at noon: kept as they went out, in no file now.
    plan, _, _ = local_day(sample, today, now=first)
    out = write_day(sample, plan, first)
    handed = {(r.request_id, r.occurrence, r.part, r.system) for r in out.rows if r.result == "採用"}
    assert handed
    plan, view, g = local_day(sample, today, now=noon)
    assert plan.gone == handed and g.times and all(c.past for c in plan.candidates if c.result == "採用")
    material, _ = through_zip(material_of(sample, today, now=noon))
    result = day_tool.compute(material, (), {"run": noon})
    assert result["view"] == view and result["misses"] == []
    assert result["write"]["files"] == [] and result["write"]["taken"] == 0 and result["write"]["gone"] == []
    rows = day_tool.rows_of_json(result["write"]["rows"])
    assert set(rows.gone) == handed and all(r.result != "採用" for r in rows.rows)
    # Replaced: the rows that went out stay, with their shots.
    x = sample_inputs(sample)
    saved = save_written(x.repo, frozen(plan), noon, rows, Writing([], [], {}, []), True, 1)
    assert saved.rewrite.past == len(handed) and saved.notes == []
    left = x.repo.load_day(today.isoformat())
    assert {(r.request_id, r.occurrence, r.part, r.system) for r in left if r.result == "採用"} == handed
    assert {s.shot_id for s in x.repo.load_shots(today.isoformat())} == {s.shot_id for s in out.shots}
    # Written when the pass had gone by since 「計算」: told, with the requests' names.
    material, _ = through_zip(material_of(sample, today + timedelta(days=1), now=noon))
    tomorrow = day_tool.compute(material, (), {"run": noon + 36 * 3_600_000.0})
    assert tomorrow["write"]["gone"]
