"""scripts/build_zip.py: the viewer's config.json shipped in the zip, checked first."""
import importlib.util
import os
import types
import zipfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HERE = os.path.dirname(os.path.abspath(__file__))


def build():
    spec = importlib.util.spec_from_file_location("build_zip", os.path.join(ROOT, "scripts", "build_zip.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ships_the_viewers_config(tmp_path):
    b = build()
    target = b.main(os.path.join(HERE, "data", "viewer-config.jsonc"), str(tmp_path))
    names = zipfile.ZipFile(target).namelist()
    assert "mikage/config.jsonc" in names
    assert "mikage/metadata.txt" in names
    assert "mikage/resources/models/cleaning.onnx" in names  # (画像補正「クリーニング」)
    assert not any("/tests/" in n for n in names)


def test_the_genai_wheel_is_carried_without_its_model_builder(tmp_path):
    """onnxruntime-genai's models/ (the builder that converts a model, with its own Python) is not needed to run one."""
    b = build()
    path = tmp_path / "onnxruntime_genai-0.20.0-cp312-cp312-win_amd64.whl"
    with zipfile.ZipFile(path, "w") as w:
        for name in ("onnxruntime_genai/__init__.py", "onnxruntime_genai/onnxruntime-genai.dll", "onnxruntime_genai/models/builder.py",
                     "onnxruntime_genai/models/builders/llama.py", "onnxruntime_genai-0.20.0.dist-info/LICENSE",
                     "onnxruntime_genai-0.20.0.dist-info/RECORD"):
            w.writestr(name, "x")
    names = [n for n, _ in b.wheel_files(str(path), "onnxruntime_genai", drop=b.GENAI_DROP)]
    assert names == ["onnxruntime_genai/__init__.py", "onnxruntime_genai/onnxruntime-genai.dll", "onnxruntime_genai/LICENSE"]


def fake_wheel(folder, name: str, files=(), requires: str = "") -> str:
    """A wheel file `name` with `files` (and a METADATA saying `requires`)."""
    path = os.path.join(folder, name)
    package, version = name.split("-")[:2]
    with zipfile.ZipFile(path, "w") as w:
        for f in files:
            w.writestr(f, "x")
        w.writestr(f"{package}-{version}.dist-info/METADATA",
                   f"Metadata-Version: 2.1\nName: {package}\nVersion: {version}\nRequires-Dist: numpy>=1.21.6\n"
                   + (f"Requires-Dist: {requires}\n" if requires else ""))
    return path


ORT_FILES = ["onnxruntime/__init__.py", "onnxruntime/capi/onnxruntime.dll", "onnxruntime/capi/onnxruntime_pybind11_state.pyd",
             "onnxruntime/LICENSE", "onnxruntime/tools/x.py", "onnxruntime/transformers/y.py"]


def windows_cache(tmp_path, monkeypatch, winml: str = "0.20.0", directml: str = "1.30.1.202610302006"):
    """
    dist/wheels of a build in `tmp_path`, with both pairs (RUNTIMES): the
    DirectML one at the given versions ("" leaves the GenAI out), the CPU one
    (1.32.0, GenAI 0.20.0). pip finds nothing (what it was asked is kept).
    """
    b = build()
    monkeypatch.setattr(b, "ROOT", str(tmp_path))
    cache = tmp_path / "dist" / "wheels"
    cache.mkdir(parents=True)
    asked = []
    monkeypatch.setattr(b.subprocess, "run", lambda args, check=True: asked.append(args[4]) or types.SimpleNamespace(returncode=1))
    fake_wheel(cache, f"onnxruntime_windowsml-{directml}-cp312-cp312-win_amd64.whl", ORT_FILES + ["onnxruntime/capi/DirectML.dll"])
    fake_wheel(cache, "onnxruntime-1.32.0-cp312-cp312-win_amd64.whl", ORT_FILES + ["onnxruntime/capi/onnxruntime_providers_shared.dll"])
    if winml:
        fake_wheel(cache, f"onnxruntime_genai_winml-{winml}-cp312-cp312-win_amd64.whl",
                   ["onnxruntime_genai/__init__.py", "onnxruntime_genai/winml.txt"], "onnxruntime>=1.32.0")
    # As GenAI 0.20's real Windows wheel: its metadata says less than it needs.
    fake_wheel(cache, "onnxruntime_genai-0.20.0-cp312-cp312-win_amd64.whl", ["onnxruntime_genai/__init__.py"], "onnxruntime>=1.20.1")
    fake_wheel(cache, "sgp4-2.27-cp311-abi3-win_amd64.whl", ["sgp4/__init__.py"])
    fake_wheel(cache, "tzdata-2026.6-py2.py3-none-any.whl", ["tzdata/__init__.py"])
    return b, cache, asked


def carried(target, package: str = "onnxruntime") -> list:
    head = f"mikage/ext/win64/{package}/"
    return sorted(n[len(head):] for n in zipfile.ZipFile(target).namelist() if n.startswith(head))


def test_the_windows_zip_carries_the_directml_builds(tmp_path, monkeypatch):
    """
    2026-11-29 (QGIS の OpenCL はミカゲの AI に効いていなかった): the AI
    tools run on the PC's GPU through DirectML. ONNX Runtime's DirectML build
    is published as onnxruntime-windowsml (onnxruntime-directml stopped at
    1.24.4), the same package `onnxruntime` with DirectML.dll in capi; with
    it GenAI's Windows ML build, which ran on it on tsudo's PC (the CPU
    GenAI 0.20 did not: E602).
    """
    b, _cache, asked = windows_cache(tmp_path, monkeypatch)
    target = b.main(out_dir=str(tmp_path / "out"), win64=True)
    assert carried(target) == ["LICENSE", "__init__.py", "capi/DirectML.dll", "capi/onnxruntime.dll",
                               "capi/onnxruntime_pybind11_state.pyd"]
    assert "winml.txt" in carried(target, "onnxruntime_genai")
    assert asked == []


def cpu_pair(target) -> bool:
    return "capi/DirectML.dll" not in carried(target) and "winml.txt" not in carried(target, "onnxruntime_genai")


def test_the_cpu_builds_when_the_directml_one_is_older_than_genai_needs(tmp_path, monkeypatch, capsys):
    b, _cache, asked = windows_cache(tmp_path, monkeypatch, directml="1.28.3.202610130701")
    target = b.main(out_dir=str(tmp_path / "out"), win64=True)
    assert cpu_pair(target) and "capi/onnxruntime_providers_shared.dll" in carried(target)
    assert asked == ["onnxruntime_windowsml>=1.30"]  # A newer DirectML build asked of pip first (none here).
    assert "CPU 版を同梱" in capsys.readouterr().err


def test_a_windows_ml_genai_not_known_yet_gets_the_cpu_builds(tmp_path, monkeypatch, capsys):
    b, _cache, asked = windows_cache(tmp_path, monkeypatch, winml="0.21.0")
    target = b.main(out_dir=str(tmp_path / "out"), win64=True)
    assert cpu_pair(target) and asked == []
    assert "RUNS_ON に足す" in capsys.readouterr().err


def test_without_the_windows_ml_genai_the_cpu_builds(tmp_path, monkeypatch, capsys):
    """A closed network that brought only the CPU wheels."""
    b, _cache, asked = windows_cache(tmp_path, monkeypatch, winml="")
    target = b.main(out_dir=str(tmp_path / "out"), win64=True)
    assert cpu_pair(target) and asked == ["onnxruntime_genai_winml"]
    assert "onnxruntime_genai_winml を取得できず" in capsys.readouterr().err


def test_a_newer_directml_build_is_taken_once_there_is_one(tmp_path, monkeypatch):
    b, cache, _asked = windows_cache(tmp_path, monkeypatch, directml="1.28.3.202610130701")
    fake_wheel(cache, "onnxruntime_windowsml-1.32.0.202612010000-cp312-cp312-win_amd64.whl",
               ORT_FILES + ["onnxruntime/capi/DirectML.dll"])
    target = b.main(out_dir=str(tmp_path / "out"), win64=True)
    assert "capi/DirectML.dll" in carried(target)


def test_given_wheels_take_the_rest_of_their_pair_and_a_pair_that_does_not_run_is_refused(tmp_path, monkeypatch):
    b, cache, _asked = windows_cache(tmp_path, monkeypatch)
    # The CPU ONNX Runtime given: the CPU GenAI with it.
    target = b.main(out_dir=str(tmp_path / "out"), win64=True, onnxruntime_wheel=str(cache / "onnxruntime-1.32.0-cp312-cp312-win_amd64.whl"))
    assert cpu_pair(target)
    # The pair that failed on Windows (2026-11-29, E602): the CPU GenAI 0.20 on the DirectML build 1.30.1.
    with pytest.raises(SystemExit, match="1.32 以上が必要"):
        b.main(out_dir=str(tmp_path / "out"), win64=True,
               onnxruntime_wheel=str(cache / "onnxruntime_windowsml-1.30.1.202610302006-cp312-cp312-win_amd64.whl"),
               onnxruntime_genai_wheel=str(cache / "onnxruntime_genai-0.20.0-cp312-cp312-win_amd64.whl"))


def test_wheel_versions_are_compared_as_numbers():
    b = build()
    assert b.version_of("onnxruntime_windowsml-1.30.1.202610302006-cp312-cp312-win_amd64.whl") == (1, 30, 1, 202610302006)
    assert b._at_least((1, 30, 1, 202610302006), (1, 30, 0)) and not b._at_least((1, 30, 1), (1, 32, 0))
    assert b._at_least((1, 100, 0), (1, 32, 0))  # not as text ("1.100" < "1.32")


def test_refuses_a_broken_config(tmp_path):
    b = build()
    broken = tmp_path / "config.json"
    broken.write_text('{"satelliteCatalogs": [', encoding="utf-8")
    with pytest.raises(SystemExit):
        b.main(str(broken), str(tmp_path))


def test_locks_the_plugin_to_the_shipped_config(tmp_path):
    b = build()
    target = b.main(os.path.join(HERE, "data", "viewer-config.jsonc"), str(tmp_path), lock_config=True)
    z = zipfile.ZipFile(target)
    assert "mikage/config.lock" in z.namelist()
    assert "--lock-config" in z.read("mikage/config.lock").decode("utf-8")
    # Without the option: no lock.
    target = b.main(os.path.join(HERE, "data", "viewer-config.jsonc"), str(tmp_path))
    assert "mikage/config.lock" not in zipfile.ZipFile(target).namelist()


def test_refuses_a_lock_without_a_config(tmp_path, monkeypatch):
    b = build()
    plugin = tmp_path / "mikage"
    plugin.mkdir()
    (plugin / "metadata.txt").write_text("[general]\nversion=0.0.1\n", encoding="utf-8")
    monkeypatch.setattr(b, "PLUGIN", str(plugin))
    with pytest.raises(SystemExit):
        b.main("", str(tmp_path / "out"), lock_config=True)


def test_builds_mikage_training_from_the_same_code(tmp_path):
    """--training-only: MIKAGE 練習版, another plugin (its folder, name, icon and marker) from the same files."""
    import configparser

    b = build()
    target = b.main(os.path.join(HERE, "data", "viewer-config.jsonc"), str(tmp_path), version="0.4.0.20261126090000", training_only=True)
    assert os.path.basename(target) == "mikage_training-0.4.0.20261126090000.zip"
    z = zipfile.ZipFile(target)
    names = z.namelist()
    assert all(n.startswith("mikage_training/") for n in names)
    assert {"mikage_training/training.only", "mikage_training/config.jsonc", "mikage_training/core/edition.py",
            "mikage_training/resources/icon-training.svg", "mikage_training/help/index.html"} <= set(names)
    # The production jobs and 設定ファイル作成ツール left out; the same code otherwise (every file of the regular zip but those).
    assert not {f"mikage_training/{job}" for job in b.NOT_IN_TRAINING} & set(names)
    regular = {n.split("/", 1)[1] for n in zipfile.ZipFile(b.main("", str(tmp_path / "r"))).namelist()}
    assert regular - {n.split("/", 1)[1] for n in names} == {"scheduled_follow.py", "scheduled_tickets.py", "scheduled_watch.py", "import_observations.py", "web/config_builder.html"}
    meta = configparser.ConfigParser(interpolation=None)
    meta.read_string(z.read("mikage_training/metadata.txt").decode("utf-8"))
    general = meta["general"]
    assert general["name"] == "MIKAGE 練習版" and general["version"] == "0.4.0.20261126090000"
    assert general["icon"] == "resources/icon-training.svg" and general["tags"].endswith(",training")
    assert "練習モードだけ" in general["description"] and general["qgisminimumversion"] == "3.34"
    # The marker is what core/edition.py reads.
    from mikage.core import edition

    assert edition.MARKER == "training.only" and edition.TRAINING_ID == "mikage_training"
    # Locking makes no sense: it reads only the shipped settings file anyway.
    with pytest.raises(SystemExit):
        b.main(os.path.join(HERE, "data", "viewer-config.jsonc"), str(tmp_path), lock_config=True, training_only=True)


def test_a_marker_in_the_source_folder_is_not_shipped(tmp_path, monkeypatch):
    """A training.only left in mikage/ (to try MIKAGE 練習版 from the source) never goes into MIKAGE's zip."""
    b = build()
    plugin = tmp_path / "mikage"
    plugin.mkdir()
    (plugin / "metadata.txt").write_text("[general]\nname=MIKAGE\nversion=0.0.1\n", encoding="utf-8")
    (plugin / "training.only").write_text("x", encoding="utf-8")
    (plugin / "plugin.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(b, "PLUGIN", str(plugin))
    assert sorted(zipfile.ZipFile(b.main("", str(tmp_path / "out"))).namelist()) == ["mikage/metadata.txt", "mikage/plugin.py", "mikage/web/config_builder.html"]
