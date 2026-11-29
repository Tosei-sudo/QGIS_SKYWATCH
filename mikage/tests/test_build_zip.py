"""scripts/build_zip.py: the viewer's config.json shipped in the zip, checked first."""
import importlib.util
import os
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


def test_the_windows_zip_carries_the_directml_build_of_onnxruntime(tmp_path, monkeypatch):
    """
    2026-11-29 (QGIS の OpenCL はミカゲの AI に効いていなかった): the AI
    tools run on the PC's GPU through DirectML. Its build is published as
    onnxruntime-windowsml (onnxruntime-directml stopped at 1.24.4), with
    the same package `onnxruntime`, DirectML.dll in capi.
    """
    b = build()
    wheels = {
        "onnxruntime_windowsml": ("onnxruntime_windowsml-1.30.1.202610302006-cp312-cp312-win_amd64.whl",
                                  ["onnxruntime/__init__.py", "onnxruntime/capi/onnxruntime.dll", "onnxruntime/capi/DirectML.dll",
                                   "onnxruntime/capi/onnxruntime_pybind11_state.pyd", "onnxruntime/LICENSE", "onnxruntime/tools/x.py",
                                   "onnxruntime/transformers/y.py"]),
        "onnxruntime_genai": ("onnxruntime_genai-0.20.0-cp312-cp312-win_amd64.whl", ["onnxruntime_genai/__init__.py"]),
        "sgp4": ("sgp4-2.27-cp311-abi3-win_amd64.whl", ["sgp4/__init__.py"]),
        "tzdata": ("tzdata-2026.6-py2.py3-none-any.whl", ["tzdata/__init__.py"]),
    }
    asked = []

    def wheel(package, given, cache, tag="win_amd64"):
        asked.append(package)
        name, files = wheels[package]
        path = tmp_path / name
        with zipfile.ZipFile(path, "w") as w:
            for f in files:
                w.writestr(f, "x")
        return str(path)

    monkeypatch.setattr(b, "wheel", wheel)
    target = b.main(out_dir=str(tmp_path / "out"), win64=True)
    assert asked[0] == b.ONNXRUNTIME_WHEEL == "onnxruntime_windowsml"
    names = set(zipfile.ZipFile(target).namelist())
    carried = sorted(n for n in names if n.startswith("mikage/ext/win64/onnxruntime/"))
    assert carried == ["mikage/ext/win64/onnxruntime/LICENSE", "mikage/ext/win64/onnxruntime/__init__.py",
                       "mikage/ext/win64/onnxruntime/capi/DirectML.dll", "mikage/ext/win64/onnxruntime/capi/onnxruntime.dll",
                       "mikage/ext/win64/onnxruntime/capi/onnxruntime_pybind11_state.pyd"]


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
    # A production job left out; the same code otherwise (every file of the regular zip but that one).
    assert "mikage_training/scheduled_follow.py" not in names
    regular = {n.split("/", 1)[1] for n in zipfile.ZipFile(b.main("", str(tmp_path / "r"))).namelist()}
    assert regular - {n.split("/", 1)[1] for n in names} == {"scheduled_follow.py"}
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
    assert sorted(zipfile.ZipFile(b.main("", str(tmp_path / "out"))).namelist()) == ["mikage/metadata.txt", "mikage/plugin.py"]
