"""
観測記録の個人設定 (QgsSettings, per user profile: docs/architecture.md, 設定を機能ごとに). Read
through qgis_io/settings.py as before (it lists them); a new one of this feature goes here.
"""
from __future__ import annotations

import os
import uuid
from typing import Optional

from ..qsettings import pref, set_pref

#: The values kept only while this QGIS runs: the images listed without their files (their footprints' layers
#: follow the list). tsudo 2026-11-26: 画像なしの画像カタログから観測結果を入れたあと、QGIS を落として、また
#: 立ち上げると、レイヤーが残っている. As the images opened (their layers go when QGIS closes): the next QGIS
#: starts with none listed, their records stay. A new project, another store, the plugin reloaded keep them.
RUN_KEYS = ("listed_images/",)
#: This QGIS's mark, in its environment (a reloaded plugin keeps it): `<process id>-<8 letters>`.
RUN_ENV = "MIKAGE_QGIS_RUN"


def qgis_run() -> str:
    """
    This run of QGIS: the same until it closes (the plugin reloaded too), another at its next start (the 8
    letters: the process id may come again), and in a QGIS started from this one (it has the environment).
    """
    pid = str(os.getpid())
    known = os.environ.get(RUN_ENV, "")
    if known.split("-")[0] == pid:
        return known
    run = f"{pid}-{uuid.uuid4().hex[:8]}"
    os.environ[RUN_ENV] = run
    return run


class SettingsPrefs:
    """
    The observation book's small values in QgsSettings: what the last record said (per store), the records
    waiting to be sent, and the images listed without their files (per store, only while this QGIS runs: RUN_KEYS).
    """

    def get(self, key: str) -> Optional[str]:
        v = pref("observations/" + key)
        if v and key.startswith(RUN_KEYS) and pref("observations/run/" + key) != qgis_run():
            return None  # kept by an earlier run of QGIS
        return v or None

    def set(self, key: str, value: str) -> None:
        set_pref("observations/" + key, value)
        if key.startswith(RUN_KEYS):
            set_pref("observations/run/" + key, qgis_run())


def point_count_setting() -> int:
    """How many clicks a record takes (1 a point; 2 rear and front; 3 and 4 the sides too); 「2 点」 of before as 2."""
    v = pref("observations/points")
    if v in ("1", "2", "3", "4"):
        return int(v)
    return 2 if pref("observations/two_point") == "1" else 1


def set_point_count(n: int) -> None:
    set_pref("observations/points", str(n))


#: How the observations' marks are drawn: as they were, outlines only (no fill), or hidden (the input being made stays).
MARK_STYLES = ("normal", "outline", "hidden")


def mark_style() -> str:
    """The observations' marks on the map ('normal' unless chosen)."""
    v = pref("observations/marks")
    return v if v in MARK_STYLES else "normal"


def set_mark_style(style: str) -> None:
    set_pref("observations/marks", style if style in MARK_STYLES else "normal")


def class_in_labels() -> bool:
    """
    「地図のラベルに分類名を表示」 (観測記録 ▸ 画像 ▾; tsudo 2026-12-25: 通報と同じ「分類名(名前)」を地図でも, 「オプトアウトにして」): the
    things' labels on the map (and the report's map) by their finest class and name, いずも型(かが); on unless turned off
    (the name alone).
    """
    return pref("observations/classInLabels") != "0"


def set_class_in_labels(on: bool) -> None:
    set_pref("observations/classInLabels", "1" if on else "0")


def carry_last_values() -> bool:
    """
    「新規の記録に前回の種別・活動・確度を入れる」 (観測記録 ▸ 管理 ▸ 設定; tsudo 2026-12-02: the last ones carried over
    into every new record, to be chosen): off unless turned on, a new record then starts empty.
    """
    return pref("observations/carryLast") == "1"


def set_carry_last_values(on: bool) -> None:
    set_pref("observations/carryLast", "1" if on else "0")


def stop_after_record() -> bool:
    """
    「記録したらクリック記録を止める」 (観測記録 ▸ 管理 ▸ 設定; tsudo 2026-12-02: 「記録モードにして、確定したとき、マップ
    移動するために外す人もいるので、一回確定したら記録モードが外せるオプションがほしい」): off unless turned on.
    """
    return pref("observations/stopAfterRecord") == "1"


def set_stop_after_record(on: bool) -> None:
    set_pref("observations/stopAfterRecord", "1" if on else "0")


def stop_after_done() -> bool:
    """
    「担当を完了したらクリック記録を止める」 (観測記録 ▸ 管理 ▸ 設定; tsudo 2026-12-05: 「完了を記録したら、観測記録の
    作成モードから抜けるオプションがほしい。これはオプトアウトかな」): on unless turned off.
    """
    return pref("observations/stopAfterDone") != "0"


def set_stop_after_done(on: bool) -> None:
    set_pref("observations/stopAfterDone", "1" if on else "0")


def list_in_view() -> bool:
    """
    「一覧は地図の表示範囲の記録だけ」 (観測記録 ▸ 管理 ▸ 設定; tsudo 2026-12-15: 「表示範囲の観測記録だけを出す方法が
    あってもいいかも」「動作設定は、設定の中にオプトアウトで入れるのがいいかな？」): on unless turned off.
    """
    return pref("observations/listInView") != "0"


def set_list_in_view(on: bool) -> None:
    set_pref("observations/listInView", "1" if on else "0")


def kind_buttons() -> bool:
    """
    「分類の選択肢が多いとき」 (観測記録 ▸ 管理 ▸ 設定; tsudo 2026-12-25: 「長くなってもボタンがいい人もいるみたいだから、
    オプションでリストかボタンもできるように」): True 「ボタン」, every class of a level a button however many there are;
    False 「リスト」 (unless chosen), as before. Every place a class is chosen by its levels follows it
    (ui/kind_levels.py); the individuals under them do not (「ほか n ▾」 stays: 「あくまで分類のステップだけ」).
    """
    return pref("observations/kindButtons") == "1"


def set_kind_buttons(on: bool) -> None:
    set_pref("observations/kindButtons", "1" if on else "0")


def form_backup() -> Optional[dict]:
    """
    The form being typed, kept every few seconds (tsudo 2026-12-05: QGIS closed half way): what it said, its
    store, image and place; None when nothing is kept (the form saved, let go, or closed as usual).
    """
    import json

    text = pref("observations/formBackup")
    if not text:
        return None
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def set_form_backup(value: Optional[dict]) -> None:
    import json

    set_pref("observations/formBackup", json.dumps(value, ensure_ascii=False) if value else "")

