"""練習モード's key of the settings file (core/setting.py; what is inside it: settings.py)."""
from __future__ import annotations

from ..setting import setting
from .settings import DEFAULT_TRAINING, TrainingSettings, training_settings_of


class TrainingKeys:
    #: `training`: 練習モード (false hides it; `config`: the organisation's own practice settings file).
    training: TrainingSettings = setting("training", training_settings_of, DEFAULT_TRAINING)
