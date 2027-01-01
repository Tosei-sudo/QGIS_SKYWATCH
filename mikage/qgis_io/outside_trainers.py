"""
学習の方法を足す入口: training methods other plugins bring to 「AI 学習（物体検出）」 (docs/features/ai.md
「学習の方法を足す入口」; the first is MIKAGE for AI's LibreYOLO26, tsudo 2027-01-01).

A plugin offers them by a method `mikage_trainers()` giving a list of trainers; they are looked for when
the tool is opened, so the order the plugins are loaded in does not matter, and without one the tool is
as it always was. A trainer has:

- `api`: API below (another number is left out, with a line in the log)
- `key` (kept in the model), `label` (in the list 「ネットワーク」), `tiles` (the input sizes it takes)
- `problem() -> str`: why it cannot be used now ("" when it can)
- `continues(onnx) -> bool`: whether it can train that model of its own further
- `train(job, progress, log, cancelled) -> dict`, called off the main thread: trains on the folder MIKAGE
  wrote (qgis_io/train_files.py) and writes `job["out"]`, an ONNX file 「物体検出（AI）」 reads. What the
  model is called, its classes' names and its history MIKAGE writes into the file itself afterwards.
  `job`: folder, out, base (the model trained further, or ""), size (small・medium・large), classes (how
  many; those of `base` first), epochs, tile, batch, lr (0: its own), seed. It gives `epochs` (done),
  `stopped`, `best` ({"map50", "map", "epoch"} or None) and, if it likes, `seconds`, `loss` and what it used
  (`device`, `batch`, `lr`), kept in the history. What goes wrong it raises, the text in the person's words.
"""
from __future__ import annotations

from typing import Optional

from qgis.core import Qgis, QgsMessageLog

API = 1
LOG_TAG = "MIKAGE"


def trainers() -> list:
    """The trainers of the plugins loaded now."""
    try:
        import qgis.utils
        plugins = dict(qgis.utils.plugins)
    except Exception:  # noqa: BLE001 (outside QGIS)
        return []
    out = []
    for name, plugin in plugins.items():
        give = getattr(plugin, "mikage_trainers", None)
        if not callable(give):
            continue
        try:
            for trainer in give():
                if trainer.api == API:
                    out.append(trainer)
                else:
                    _log(f"「{trainer.label}」は使用不可: {name} と MIKAGE の版が合わない（入口の版 {trainer.api}、MIKAGE は {API}）")
        except Exception as error:  # noqa: BLE001 (another plugin's: the tool goes on without it)
            _log(f"{name} の学習の方法は読み込み不可: {type(error).__name__}: {error}")
    return out


def trainer_of(key: str) -> Optional[object]:
    """The trainer a model was trained with (`arch` in the model), if its plugin is here."""
    return next((t for t in trainers() if t.key == key), None)


def _log(text: str) -> None:
    QgsMessageLog.logMessage(text, LOG_TAG, Qgis.MessageLevel.Warning, notifyUser=False)
