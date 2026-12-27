"""The AI models' keys of the settings file (core/setting.py)."""
from __future__ import annotations

from ..setting import setting
from .model_config import AiModelConfig, ai_model_of
from .transfer import DetectionOutput, detection_output_of


class AiKeys:
    #: The AI models offered in 「物体検出（AI）」 and 「クリック抽出（AI）」.
    ai_models: list[AiModelConfig] = setting("aiModels", ai_model_of, make=list, listed=True)
    #: `detectionOutputs`: the Esri layers the results of 「物体検出（AI）」 are written to.
    detection_outputs: list[DetectionOutput] = setting("detectionOutputs", detection_output_of, make=list, listed=True)
