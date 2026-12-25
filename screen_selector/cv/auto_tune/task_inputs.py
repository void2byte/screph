"""Frozen ROI, editor and model inputs shared by agent and panel jobs."""

from dataclasses import dataclass
from copy import deepcopy
from hashlib import sha256
import json

import numpy as np

from llm.core.profiles import LLMProfileService
from .preview import AutoTunePreviewRequest


def digest(value):
    return sha256(
        json.dumps(
            value, sort_keys=True, allow_nan=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


@dataclass(frozen=True)
class AutoTuneInput:
    revision: str
    request: AutoTunePreviewRequest
    analysis_image: np.ndarray
    request_image: np.ndarray
    context_shape: tuple
    config: object
    route: tuple | None


def settings_for(panel):
    return getattr(getattr(panel, "mw", None), "settings_manager", None)


def task_context(panel):
    from vision.auto_tune.config import get_config, TuningMode
    from screen_selector.cv.panel.constants import get_current_algo_mode_key
    from screen_selector.cv.settings_access import cv_method_catalog_mode_for_panel
    from screen_selector.cv.pipeline.authoring_scope import active_authoring_scope

    if getattr(panel, "_selection_context_status", "") == "editing":
        raise ValueError("Finish editing the ROI geometry before using auto-tune")
    if active_authoring_scope(panel) is not None:
        raise ValueError("Finish the CV variant comparison before using auto-tune")
    token = panel.current_selection_context_token().stable_key
    if not token:
        raise ValueError("CV source identity is unavailable")
    editor = panel.method_params_editor
    catalog_mode = cv_method_catalog_mode_for_panel(panel)
    if catalog_mode is None:
        raise ValueError("CV method catalog is unavailable")
    mode = get_current_algo_mode_key(panel)
    if mode != editor.get_mode():
        raise ValueError("CV method selection and editor disagree")
    config = get_config(settings_for(panel))
    route = None
    if config.mode == TuningMode.LLM_ONLY:
        route = LLMProfileService(settings_for(panel)).resolve_profile_and_model(
            feature="cv"
        )
        if not route[0].enabled or not route[1]:
            raise ValueError("Configure an enabled CV model first")
    raw = dict(editor.get_params())
    payload = {
        "context": token,
        "editor": id(editor),
        "mode": mode,
        "catalog_mode": catalog_mode.value,
        "params": raw,
        "config": config.to_dict(),
        "profile": vars(route[0]) if route else None,
        "model": route[1] if route else "",
        "full_image": bool(panel.apply_to_full_image_chk.isChecked()),
    }
    return digest(payload), mode, raw, config, route


def freeze_input(panel, *, expected_revision, operation, user_goal=""):
    from .ui import prepare_tuning_images

    before, mode, params, config, route = task_context(panel)
    if before != expected_revision:
        raise ValueError("ROI, method, parameters or CV connection changed")
    if operation not in {"parameters", "method_and_parameters"}:
        raise ValueError("Unsupported CV auto-tune operation")
    if not isinstance(user_goal, str) or len(user_goal) > 4000:
        raise ValueError("CV task instructions exceed 4000 characters")
    analysis, request, context = prepare_tuning_images(panel)
    copies, total = [], 0
    for original in (analysis, request):
        if (
            not isinstance(original, np.ndarray)
            or original.dtype != np.uint8
            or original.ndim not in {2, 3}
        ):
            raise ValueError("CV auto-tune needs a real image source")
        if not 0 < original.shape[0] * original.shape[1] <= 24_000_000:
            raise ValueError("CV auto-tune image exceeds 24 million pixels")
        total += original.nbytes
        if total > 128 * 1024 * 1024:
            raise ValueError("CV auto-tune inputs exceed 128 MiB")
        owned = np.array(original, copy=True, order="C")
        owned.setflags(write=False)
        copies.append(owned)
    if task_context(panel)[0] != before:
        raise ValueError("CV context changed while freezing images")
    return AutoTuneInput(
        before,
        AutoTunePreviewRequest(
            mode, deepcopy(params), user_goal, operation == "method_and_parameters"
        ),
        *copies,
        tuple(context.shape) if context is not None else (),
        deepcopy(config),
        route,
    )
