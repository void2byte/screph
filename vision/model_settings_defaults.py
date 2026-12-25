"""Default settings for vision model runtimes."""

from __future__ import annotations

import os
from copy import deepcopy
from typing import Any

from utils.app_paths import get_runtime_file


_MODELS_DIR = os.fspath(get_runtime_file("ml_models"))

SAM_SETTINGS_DEFAULTS: dict[str, Any] = {
    "models_dir": os.path.join(_MODELS_DIR, "sam"),
    "default_backend": "SAM-Efficient",
    "autoload": True,
    "mobile": {"checkpoint": ""},
    "fast": {"checkpoint": ""},
    "efficient": {"checkpoint": ""},
}

YOLO_SETTINGS_DEFAULTS: dict[str, Any] = {
    "models_dir": os.path.join(_MODELS_DIR, "yolo"),
    "use_gpu": False,
    "autoload": False,
    "active_segment_model": "",
    "active_detect_model": "",
    "active_pose_model": "",
    "confidence_threshold": 0.5,
    "nms_threshold": 0.45,
    "max_detections": 300,
}

OMNIPARSER_SETTINGS_DEFAULTS: dict[str, Any] = {
    "models_dir": os.path.join(_MODELS_DIR, "omniparser"),
    "gpu_enabled": False,
}

MODEL_SETTINGS_DEFAULTS: dict[str, Any] = {
    "sam": SAM_SETTINGS_DEFAULTS,
    "yolo": YOLO_SETTINGS_DEFAULTS,
    "omniparser": OMNIPARSER_SETTINGS_DEFAULTS,
}


def model_setting_default(key: str, fallback: Any = None) -> Any:
    current: Any = MODEL_SETTINGS_DEFAULTS
    for part in str(key or "").split("."):
        if not isinstance(current, dict) or part not in current:
            return deepcopy(fallback)
        current = current[part]
    return deepcopy(current)
