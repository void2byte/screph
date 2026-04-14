from __future__ import annotations

from typing import Any, Dict, Optional
import uuid
import json
from pathlib import Path

from ..utils import get_logger
from .models import (
    PipelineSpec,
    deserialize_pipeline_spec,
    serialize_pipeline_spec,
    new_step,
)

logger = get_logger(__name__)

PIPELINE_SETTINGS_KEY = "cv_panel.pipeline.last_spec"
PIPELINE_PRESETS_KEY = "cv_panel.pipeline.user_presets"
PIPELINE_LAST_PRESET_KEY = "cv_panel.pipeline.last_preset"


def _get_setting(sm, key: str, default):
    try:
        return sm.get_setting(key, default)
    except Exception as exc:
        logger.debug(
            "Pipeline persistence: failed to read setting %s; using default",
            key,
            exc_info=exc,
        )
        return default


def _set_setting(sm, key: str, value) -> bool:
    try:
        sm.set_setting(key, value)
        return True
    except Exception as exc:
        logger.debug(
            "Pipeline persistence: failed to write setting %s",
            key,
            exc_info=exc,
        )
        return False


def load_pipeline_spec(panel) -> PipelineSpec:
    sm = getattr(getattr(panel, "mw", None), "settings_manager", None)
    if not sm:
        return PipelineSpec()
    raw = _get_setting(sm, PIPELINE_SETTINGS_KEY, None)
    return deserialize_pipeline_spec(raw)


def save_pipeline_spec(panel, spec: PipelineSpec) -> None:
    sm = getattr(getattr(panel, "mw", None), "settings_manager", None)
    if not sm:
        return
    _set_setting(sm, PIPELINE_SETTINGS_KEY, serialize_pipeline_spec(spec))


def load_pipeline_spec_if_any(panel) -> Optional[PipelineSpec]:
    sm = getattr(getattr(panel, "mw", None), "settings_manager", None)
    if not sm:
        return None
    raw = _get_setting(sm, PIPELINE_SETTINGS_KEY, None)
    if raw is None:
        return None
    return deserialize_pipeline_spec(raw)


def get_builtin_pipeline_presets() -> Dict[str, PipelineSpec]:
    return {
        "Edges → Contours": PipelineSpec(
            steps=[
                new_step(
                    "canny",
                    {"threshold1": 50, "threshold2": 150, "blur": 3},
                ),
                new_step(
                    "extract_contours",
                    {"area_min": 10, "area_max": 999999, "circularity_min": 0.0},
                ),
            ]
        ),
        "HSV Mask → Morph → Contours": PipelineSpec(
            steps=[
                new_step(
                    "hsv_mask",
                    {
                        "h_min": 0,
                        "h_max": 180,
                        "s_min": 0,
                        "s_max": 255,
                        "v_min": 200,
                        "v_max": 255,
                    },
                ),
                new_step(
                    "morph",
                    {"open_k": 0, "close_k": 3, "erode_k": 0, "dilate_k": 0},
                ),
                new_step(
                    "extract_contours",
                    {"area_min": 10, "area_max": 999999, "circularity_min": 0.0},
                ),
            ]
        ),
        "GrabCut → Morph → Contours": PipelineSpec(
            steps=[
                new_step("grabcut", {"iterations": 5}),
                new_step(
                    "morph",
                    {"open_k": 0, "close_k": 3, "erode_k": 0, "dilate_k": 0},
                ),
                new_step(
                    "extract_contours",
                    {"area_min": 10, "area_max": 999999, "circularity_min": 0.0},
                ),
            ]
        ),
        "YOLO UI (classes) → Contours": PipelineSpec(
            steps=[
                new_step(
                    "yolo_seg",
                    {
                        "model_path": "yolov8n-seg.pt",
                        "confidence": 0.5,
                        "pick_strategy": "all",
                        "custom_classes": "button, icon, text field, checkbox, radio button, slider, dialog, menu",
                    },
                ),
                new_step(
                    "extract_contours",
                    {"area_min": 10, "area_max": 999999, "circularity_min": 0.0},
                ),
            ]
        ),
    }


def load_user_pipeline_presets(panel) -> Dict[str, PipelineSpec]:
    sm = getattr(getattr(panel, "mw", None), "settings_manager", None)
    if not sm:
        return {}
    raw = _get_setting(sm, PIPELINE_PRESETS_KEY, None)
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, PipelineSpec] = {}
    for name, data in raw.items():
        if not isinstance(name, str) or not name.strip():
            continue
        out[name] = deserialize_pipeline_spec(data)
    return out


def save_user_pipeline_preset(panel, name: str, spec: PipelineSpec) -> None:
    sm = getattr(getattr(panel, "mw", None), "settings_manager", None)
    if not sm:
        return
    preset_name = str(name or "").strip()
    if not preset_name:
        preset_name = f"Preset {uuid.uuid4()}"
    raw = _get_setting(sm, PIPELINE_PRESETS_KEY, {}) or {}
    if not isinstance(raw, dict):
        raw = {}
    raw[preset_name] = serialize_pipeline_spec(spec)
    _set_setting(sm, PIPELINE_PRESETS_KEY, raw)


def delete_user_pipeline_preset(panel, name: str) -> bool:
    sm = getattr(getattr(panel, "mw", None), "settings_manager", None)
    if not sm:
        return False
    preset_name = str(name or "").strip()
    if not preset_name:
        return False
    raw = _get_setting(sm, PIPELINE_PRESETS_KEY, {}) or {}
    if not isinstance(raw, dict) or preset_name not in raw:
        return False
    raw.pop(preset_name, None)
    return _set_setting(sm, PIPELINE_PRESETS_KEY, raw)


def load_last_preset_name(panel) -> Optional[str]:
    sm = getattr(getattr(panel, "mw", None), "settings_manager", None)
    if not sm:
        return None
    name = _get_setting(sm, PIPELINE_LAST_PRESET_KEY, None)
    if not isinstance(name, str) or not name.strip():
        return None
    return name.strip()


def save_last_preset_name(panel, name: Optional[str]) -> None:
    sm = getattr(getattr(panel, "mw", None), "settings_manager", None)
    if not sm:
        return
    _set_setting(sm, PIPELINE_LAST_PRESET_KEY, (name or "").strip())


def export_pipeline_presets(panel, path: str, include_builtin: bool = False) -> None:
    out: Dict[str, Any] = {}
    if include_builtin:
        for name, spec in get_builtin_pipeline_presets().items():
            out[name] = serialize_pipeline_spec(spec)
    for name, spec in load_user_pipeline_presets(panel).items():
        out[name] = serialize_pipeline_spec(spec)
    Path(path).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")


def import_pipeline_presets(panel, path: str, overwrite: bool = False) -> Dict[str, int]:
    raw_text = Path(path).read_text(encoding="utf-8")
    data = json.loads(raw_text)
    if isinstance(data, dict) and "presets" in data and isinstance(data["presets"], dict):
        data = data["presets"]
    if not isinstance(data, dict):
        return {"imported": 0, "skipped": 0, "overwritten": 0}

    existing = load_user_pipeline_presets(panel)
    imported = 0
    skipped = 0
    overwritten_count = 0

    for name, spec_data in data.items():
        if not isinstance(name, str) or not name.strip():
            continue
        preset_name = name.strip()
        if preset_name in get_builtin_pipeline_presets():
            skipped += 1
            continue
        if preset_name in existing and not overwrite:
            skipped += 1
            continue
        spec = deserialize_pipeline_spec(spec_data)
        if not spec.steps:
            skipped += 1
            continue
        if preset_name in existing and overwrite:
            overwritten_count += 1
        save_user_pipeline_preset(panel, preset_name, spec)
        imported += 1

    return {"imported": imported, "skipped": skipped, "overwritten": overwritten_count}
