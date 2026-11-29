"""
Builds the plugin's zip for QGIS (Plugins → Install from ZIP): dist/mikage-<version>.zip, tests left out.

    python3 scripts/build_zip.py                      # the plugin alone (or with mikage/config.json if present)
    python3 scripts/build_zip.py --config my.json     # with a settings file shipped as mikage/config.json
    python3 scripts/build_zip.py --config my.json --lock-config   # ...and the plugin reads only that file
    python3 scripts/build_zip.py --win64              # the Windows zip: -win64.zip, with onnxruntime, onnxruntime-genai, sgp4 and tzdata inside
    python3 scripts/build_zip.py --version 0.4.0.20261108123000   # the zip's metadata.txt says this version (scripts/make_plugin_repo.py)
    python3 scripts/build_zip.py --training-only      # MIKAGE 練習版: dist/mikage_training-<version>.zip (with --win64 / --config too)

MIKAGE 練習版 (--training-only) is the same code as another plugin: its
folder (QGIS's plugin id) is mikage_training, its metadata.txt names it
「MIKAGE 練習版」, and the marker mikage_training/training.only makes it run
練習モード only (mikage/core/edition.py). A settings file shipped with it
(--config) is read only for what 練習モード takes of a production (the
`training` settings, the masters, the practice catalogs, the
organisation's exercises); without one it practises on the built-in sample.
scheduled_follow.py (a production job) is left out of it.

The Windows zip carries ONNX Runtime (for the AI tools, built for QGIS's
Python 3.12: its DirectML build when GenAI runs on it, so the AI tools run
on the PC's GPU when it has one; else its CPU build), ONNX Runtime GenAI (文章の手伝い's small generative model, on
that ONNX Runtime; its model converter left out), sgp4 (the C++ accelerated
orbits, any Python from 3.11) and tzdata (the time zone database Windows
lacks, for the settings file's timeZone) in mikage/ext/win64, used when QGIS
has none of its own. Their wheels are downloaded with pip (from PyPI, or the
index pip is set to) unless given with --onnxruntime-wheel /
--onnxruntime-genai-wheel / --sgp4-wheel / --tzdata-wheel.

A shipped settings file is read when the person has not chosen one in the
settings dialog. It is checked first: the zip is not made when it cannot be
read or has problems (a `token` in it is one: sign-in is the settings
file's `signIn`, so nothing secret travels with the zip). With --lock-config the zip
also carries mikage/config.lock: the plugin then reads only the
shipped file and a file chosen in the settings dialog is ignored.
"""
import argparse
import configparser
import glob
import os
import re
import subprocess
import sys
import zipfile
from typing import Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(ROOT, "mikage")
SKIP_DIRS = {"__pycache__", "tests", ".pytest_cache"}
#: Shipped settings files in the plugin folder (left out when --config gives another).
BUNDLED = ("config.json", "config.jsonc")
#: The marker that locks the plugin to its shipped settings file (qgis_io/settings.LOCK_NAME).
LOCK = "config.lock"
LOCK_TEXT = "同梱の設定ファイル（config.json / config.jsonc）だけを読む。ほかの設定ファイルは指定不可（scripts/build_zip.py --lock-config）\n"
#: The plugin's folder in the zip (QGIS's plugin id), by version (core/edition.py's FULL_ID / TRAINING_ID).
FOLDERS = {False: "mikage", True: "mikage_training"}
#: MIKAGE 練習版's marker (core/edition.MARKER) and its text.
TRAINING_MARKER = "training.only"
TRAINING_MARKER_TEXT = "MIKAGE 練習版: 練習モードだけで動く（scripts/build_zip.py --training-only）\n"
#: What MIKAGE 練習版 leaves out of the plugin's folder: a production job run without QGIS.
NOT_IN_TRAINING = {"scheduled_follow.py"}
#: MIKAGE 練習版's metadata.txt lines (the rest as metadata.txt has them).
TRAINING_METADATA = {
    "name": "MIKAGE 練習版",
    "description": "MIKAGE 練習版: 練習モードだけで動く MIKAGE（研修用）。起動すると練習用のデータで動き、本番には切り替えない（Training-only edition of MIKAGE）",
    "about": ("MIKAGE と同じコードで、練習モード（練習用のデータ、チュートリアル、判読の練習）だけを使える版。QGIS を起動すると自動で練習モードに入り、"
              "本番の設定ファイルや表には切り替えない。同梱の設定ファイルからは、練習モードが本番から読むもの（衛星や分類体系、練習用の画像カタログ、"
              "組織の判読の練習）だけを使う。本番の MIKAGE と同じ QGIS に入れられ（同時に有効にはしない）、個人設定も別に持つ。"),
    "icon": "resources/icon-training.svg",
}
#: Where the Windows zip keeps its packages (under the plugin's folder: mikage/ext/win64).
WIN64_SUB = "ext/win64"
#: The ONNX Runtime carried, the first of these that ONNX Runtime GenAI can run on (GENAI_NEEDS):
#: GenAI on Windows does not start on an older one (2026-11-29: GenAI 0.20 on the DirectML build 1.30.1 → "DLL
#: initialization routine failed", E602, though it ran on Linux). First the DirectML build (DirectML.dll inside: the AI
#: tools on any DirectX 12 GPU, NVIDIA, AMD or Intel, and the CPU without one; the same package `onnxruntime`),
#: published as onnxruntime-windowsml since 1.25 (the name onnxruntime-directml stopped at 1.24.4); else the CPU build.
#: DirectML's builds come out later than the CPU's (2026-11-29: 1.30.1 against 1.32.0).
ONNXRUNTIME_WHEELS = ("onnxruntime_windowsml", "onnxruntime")
#: The DirectML build, for messages.
ONNXRUNTIME_WHEEL = ONNXRUNTIME_WHEELS[0]
#: The ONNX Runtime (major, minor) each ONNX Runtime GenAI (major, minor) needs, as PyPI lists them (2026-11-29). Not
#: read from the wheel: GenAI 0.20's Windows wheel says onnxruntime>=1.20.1, yet needs 1.32 (the Linux one says so).
#: A GenAI not listed here gets the CPU build (add it once it has run on Windows on the DirectML build).
GENAI_NEEDS = {(0, 15): (1, 28), (0, 16): (1, 30), (0, 17): (1, 30), (0, 18): (1, 31), (0, 19): (1, 31), (0, 20): (1, 32)}
#: What of ONNX Runtime's package is carried: its core (the converters, quantization and tools are left out).
ONNXRUNTIME_KEEP = {"__init__.py", "capi", "LICENSE", "ThirdPartyNotices.txt", "Privacy.md"}
#: What of ONNX Runtime GenAI's package is left out: its model converter (run once by an administrator, with PyTorch, not in QGIS).
GENAI_DROP = {"models"}
#: QGIS's Python on Windows, which the carried ONNX Runtime is built for.
WIN_PYTHON = "3.12"


def check_config(path: str) -> list[str]:
    """What is wrong in a settings file (as the plugin reads it; a `token` left in it is one)."""
    sys.path.insert(0, ROOT)
    from mikage.core.config import read_config_file

    _, problems = read_config_file(path)
    return problems


def version_of(path: str) -> tuple:
    """A wheel's version from its file name, as numbers (1.30.1.202610302006 → (1, 30, 1, 202610302006))."""
    parts = os.path.basename(path).split("-")
    return tuple(int(n) for n in re.findall(r"\d+", parts[1])) if len(parts) > 1 else ()


def _at_least(version: tuple, least: tuple) -> bool:
    return version[:len(least)] >= least


def wheel(package: str, given: str, cache: str, tag: str = "win_amd64", least: tuple = ()) -> str:
    """
    A Windows (win_amd64, or `tag`: `none-any` for pure Python) wheel of
    `package`: the one given, else the newest in `cache`, else one downloaded
    with pip into `cache`. `least`: a version at least that (in `cache`, else
    asked of pip), "" when there is none.
    """
    if given:
        return given
    os.makedirs(cache, exist_ok=True)

    def newest() -> str:
        found = [f for f in glob.glob(os.path.join(cache, f"{package}-*{tag}.whl")) if _at_least(version_of(f), least)]
        return max(found, key=version_of) if found else ""

    if newest():
        return newest()
    spec = package + (f">={'.'.join(map(str, least))}" if least else "")
    done = subprocess.run([sys.executable, "-m", "pip", "download", spec, "--only-binary=:all:", "--platform", "win_amd64",
                           "--python-version", WIN_PYTHON, "--no-deps", "-d", cache], check=not least)
    if newest():
        return newest()
    if least and done.returncode:
        return ""
    raise SystemExit(f"{package} の Windows 用 wheel を取得できず")


def onnxruntime_needed(genai_wheel: str) -> Optional[tuple]:
    """The ONNX Runtime (major, minor) a GenAI wheel needs on Windows (GENAI_NEEDS), None for a version not listed there."""
    return GENAI_NEEDS.get(version_of(genai_wheel)[:2])


def choose_onnxruntime(given: str, genai_wheel: str, cache: str) -> str:
    """
    The ONNX Runtime wheel to carry: `given` (refused when GenAI does not
    run on it), else the DirectML build when GenAI runs on it, else the CPU
    build (the newest).
    """
    least = onnxruntime_needed(genai_wheel)
    genai = os.path.basename(genai_wheel)
    if given:
        if least and not _at_least(version_of(given), least):
            raise SystemExit(f"{os.path.basename(given)} では {genai} が動かない（ONNX Runtime {'.'.join(map(str, least))} 以上が必要。"
                             "Windows では文章の手伝いが E602 になる）")
        return given
    if least:
        directml = wheel(ONNXRUNTIME_WHEELS[0], "", cache, least=least)
        if directml:
            return directml
        why = f"{genai} が {'.'.join(map(str, least))} 以上を求め、DirectML 版（{ONNXRUNTIME_WHEELS[0]}）にはまだないため"
    else:
        why = f"{genai} の求める ONNX Runtime が分からないため（Windows で確かめて scripts/build_zip.py の GENAI_NEEDS に足す）"
    print(f"ONNX Runtime は CPU 版を同梱（{why}。AI の道具は CPU で動く）", file=sys.stderr)
    return wheel(ONNXRUNTIME_WHEELS[1], "", cache, least=least or ())


def wheel_files(path: str, package: str, keep=None, skip=(), drop=()) -> list[tuple[str, bytes]]:
    """The files of `package` in a wheel (top-level names in `keep` when given, those in `drop` and file names in `skip` left out), with its licence."""
    out = []
    with zipfile.ZipFile(path) as w:
        for info in w.infolist():
            parts = info.filename.split("/")
            if info.is_dir():
                continue
            if parts[0] == package and len(parts) > 1:
                if ((keep is not None and parts[1] not in keep) or (len(parts) > 2 and parts[1] in drop) or parts[-1] in skip
                        or "__pycache__" in parts):
                    continue
                out.append((info.filename, w.read(info)))
            elif parts[0].endswith(".dist-info") and parts[-1].startswith("LICENSE"):
                out.append((f"{package}/{parts[-1]}", w.read(info)))
    if not out:
        raise SystemExit(f"{os.path.basename(path)} に {package} なし")
    return out


def stamp_version(path: str, version: str, training_only: bool = False) -> str:
    """metadata.txt's text with its version line saying `version` (the rest as written; MIKAGE 練習版's name, description, about and icon)."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    text = re.sub(r"(?m)^version\s*=.*$", f"version={version}", text, count=1)
    if training_only:
        for key, value in TRAINING_METADATA.items():
            text = re.sub(rf"(?m)^{key}\s*=.*$", lambda _m: f"{key}={value}", text, count=1)
        text = re.sub(r"(?m)^(tags\s*=.*)$", lambda m: m.group(1) + ",training", text, count=1)
    return text


def main(config: str = "", out_dir: str = "", win64: bool = False, onnxruntime_wheel: str = "", sgp4_wheel: str = "",
         tzdata_wheel: str = "", lock_config: bool = False, version: str = "", onnxruntime_genai_wheel: str = "",
         training_only: bool = False) -> str:
    """
    Builds the zip; `version` (when given) replaces metadata.txt's in the zip, as an internal plugin repository needs a
    new one for each release. `training_only`: MIKAGE 練習版 (mikage_training-<version>.zip).
    """
    if training_only and lock_config:
        raise SystemExit("--training-only に --lock-config は不要（練習版はいつも同梱の設定ファイルだけを読む）")
    if version and not re.fullmatch(r"[0-9]+(\.[0-9]+)*", version):
        raise SystemExit(f"版の書き方が違う: {version}（数字とピリオドだけ、例 0.4.0.20261108123000）")
    meta = configparser.ConfigParser()
    meta.read(os.path.join(PLUGIN, "metadata.txt"), encoding="utf-8")
    version = version or meta["general"]["version"]
    shipped = config or next((os.path.join(PLUGIN, n) for n in BUNDLED if os.path.isfile(os.path.join(PLUGIN, n))), "")
    if shipped:
        problems = check_config(shipped)
        if problems:
            raise SystemExit("設定ファイルの問題:\n" + "\n".join(problems))
    # Locked: asked for, or a config.lock placed beside a config.json in the plugin folder (without --config).
    lock = lock_config or (not config and bool(shipped) and os.path.isfile(os.path.join(PLUGIN, LOCK)))
    if lock and not shipped:
        raise SystemExit("--lock-config には同梱する設定ファイルが必要（--config で指定するか mikage/config.json を置く）")
    out_dir = out_dir or os.path.join(ROOT, "dist")
    os.makedirs(out_dir, exist_ok=True)
    carried: list[tuple[str, bytes]] = []
    if win64:
        cache = os.path.join(ROOT, "dist", "wheels")
        genai = wheel("onnxruntime_genai", onnxruntime_genai_wheel, cache)
        carried += wheel_files(choose_onnxruntime(onnxruntime_wheel, genai, cache), "onnxruntime", ONNXRUNTIME_KEEP)
        carried += wheel_files(genai, "onnxruntime_genai", drop=GENAI_DROP)
        carried += wheel_files(wheel("sgp4", sgp4_wheel, cache), "sgp4", skip=("tests.py", "SGP4-VER.TLE", "tcppver.out"))
        carried += wheel_files(wheel("tzdata", tzdata_wheel, cache, "none-any"), "tzdata")
    top = FOLDERS[bool(training_only)]
    target = os.path.join(out_dir, f"{top}-{version}{'-win64' if win64 else ''}.zip")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for folder, dirs, files in os.walk(PLUGIN):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            if folder == os.path.join(PLUGIN, "help"):
                dirs[:] = [d for d in dirs if d != "src"]  # the help's parts: index.html is built from them (scripts/build_help.py)
            for name in sorted(files):
                if name.endswith(".pyc") or (folder == PLUGIN and (name in (LOCK, TRAINING_MARKER) or (config and name in BUNDLED))):
                    continue
                if folder == PLUGIN and training_only and name in NOT_IN_TRAINING:
                    continue
                path = os.path.join(folder, name)
                if folder == PLUGIN and name == "metadata.txt":
                    z.writestr(f"{top}/metadata.txt", stamp_version(path, version, training_only))
                    continue
                z.write(path, os.path.join(top, os.path.relpath(path, PLUGIN)))
        if config:
            z.write(config, os.path.join(top, "config.jsonc" if config.endswith(".jsonc") else "config.json"))
        if lock:
            z.writestr(f"{top}/{LOCK}", LOCK_TEXT)
        if training_only:
            z.writestr(f"{top}/{TRAINING_MARKER}", TRAINING_MARKER_TEXT)
        for name, data in carried:
            z.writestr(f"{top}/{WIN64_SUB}/{name}", data)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default="", help="同梱する設定ファイル（config.json）")
    parser.add_argument("--lock-config", action="store_true", help="同梱の設定ファイルに固定（受け取った人はほかの設定ファイルを指定できない）")
    parser.add_argument("--win64", action="store_true", help="Windows 版（onnxruntime・onnxruntime-genai・sgp4・tzdata を同梱、-win64.zip）")
    parser.add_argument("--onnxruntime-wheel", default="", help="同梱する ONNX Runtime の wheel（cp312 win_amd64、指定なしで DirectML 版の onnxruntime-windowsml、onnxruntime-genai が動かない版なら CPU 版の onnxruntime を pip で取得）")
    parser.add_argument("--tzdata-wheel", default="", help="同梱する tzdata の wheel（指定なしで pip で取得）")
    parser.add_argument("--onnxruntime-genai-wheel", default="", help="同梱する onnxruntime-genai の wheel（cp312 win_amd64、指定なしで pip で取得）")
    parser.add_argument("--version", default="", help="zip の metadata.txt に書く版（指定なしで metadata.txt のまま）")
    parser.add_argument("--sgp4-wheel", default="", help="同梱する sgp4 の wheel（win_amd64、指定なしで pip で取得）")
    parser.add_argument("--training-only", action="store_true", help="MIKAGE 練習版（練習モードだけで動く別のプラグイン、mikage_training-….zip）")
    args = parser.parse_args()
    print(main(args.config, win64=args.win64, onnxruntime_wheel=args.onnxruntime_wheel, sgp4_wheel=args.sgp4_wheel,
               tzdata_wheel=args.tzdata_wheel, lock_config=args.lock_config, version=args.version,
               onnxruntime_genai_wheel=args.onnxruntime_genai_wheel, training_only=args.training_only))
