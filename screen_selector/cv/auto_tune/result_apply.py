"""Apply an exact AutoTuner recommendation through the existing CV editor."""

from copy import deepcopy

from PySide6.QtCore import QSignalBlocker

from screen_selector.cv.methods.core.registry import get_method
from screen_selector.cv.methods.core.params_store import (
    load_method_params,
    save_method_params,
)
from screen_selector.cv.methods.core.param_normalization import (
    normalize_external_cv_params,
    normalize_params_against_schema,
)
from screen_selector.cv.panel.constants import (
    get_current_algo_mode_key,
    set_current_algo_mode,
)
from screen_selector.cv.panel.mode import update_visible_groups_for_mode
from screen_selector.cv.panel.params import explicit_parameter_edit, save_control_values
from screen_selector.cv.panel.roles import CVPanelRole
from screen_selector.cv.settings_access import cv_method_catalog_mode_for_panel
from .apply_params import apply_auto_tuned_params


def prepare_result_patch(panel, result):
    mode = result.suggested_mode
    catalog_mode = cv_method_catalog_mode_for_panel(panel, context="CVAutoTune.result")
    if catalog_mode is None:
        raise ValueError("CV method catalog is unavailable")
    method = get_method(mode, cv_mode=catalog_mode)
    if method is None:
        raise ValueError("The recommended CV method is unavailable in this mode")
    schema = tuple(method.get_params_schema(panel) or ())
    defaults = dict(method.get_default_params(panel) or {})
    patch = normalize_external_cv_params(
        mode, result.params, cv_mode=catalog_mode, schema=schema
    )
    if not patch:
        raise ValueError("The recommendation has no supported parameters")
    before = dict(panel.method_params_editor.get_params())
    # These are UI output preferences, not a VLM decision.
    if before.get("output_mode") and any(p.name == "output_mode" for p in schema):
        patch["output_mode"] = deepcopy(before["output_mode"])
    if mode == "Text / OCR" and "language" not in patch:
        patch["language"] = "auto"
    expected = normalize_params_against_schema(
        schema,
        {**(before if mode == get_current_algo_mode_key(panel) else defaults), **patch},
        defaults=defaults,
        include_defaults=True,
    )
    return {
        "mode": mode,
        "patch": patch,
        "before_mode": get_current_algo_mode_key(panel),
        "before_params": before,
        "after_params": expected,
    }


def apply_result_patch(panel, prepared):
    with explicit_parameter_edit(panel):
        receipt = _apply_to_editor(panel, prepared)
    panel._params_dirty = True
    save_control_values(panel)
    return receipt


def _apply_to_editor(panel, prepared):
    editor = panel.method_params_editor
    before_mode, before = prepared["before_mode"], prepared["before_params"]
    catalog_mode = cv_method_catalog_mode_for_panel(panel)
    previous_target = load_method_params(panel, prepared["mode"], cv_mode=catalog_mode)
    if get_current_algo_mode_key(panel) != before_mode or editor.get_params() != before:
        raise ValueError("CV editor changed after result preview")
    blocker = QSignalBlocker(editor)
    try:
        if not set_current_algo_mode(panel, prepared["mode"], emit_signal=False):
            raise ValueError("CV method selector rejected the recommendation")
        if prepared["mode"] != before_mode:
            editor.set_mode(prepared["mode"])
            editor.reset_to_defaults()
        if not apply_auto_tuned_params(panel, prepared["mode"], prepared["patch"]):
            raise ValueError("CV editor rejected the recommendation")
        method = get_method(
            prepared["mode"], cv_mode=cv_method_catalog_mode_for_panel(panel)
        )
        actual = normalize_params_against_schema(
            method.get_params_schema(panel),
            editor.get_params(),
            defaults=method.get_default_params(panel),
            include_defaults=True,
        )
        if (
            panel.method_params_editor is not editor
            or editor.get_mode() != prepared["mode"]
            or get_current_algo_mode_key(panel) != prepared["mode"]
            or actual != prepared["after_params"]
        ):
            raise ValueError("CV recommendation postcondition failed")
    except Exception as error:
        try:
            if panel.method_params_editor is not editor:
                raise ValueError("CV editor owner was replaced")
            if prepared["mode"] != before_mode:
                save_method_params(
                    panel, prepared["mode"], previous_target, cv_mode=catalog_mode
                )
                if (
                    load_method_params(panel, prepared["mode"], cv_mode=catalog_mode)
                    != previous_target
                ):
                    raise ValueError(
                        "Cannot restore saved parameters of the target method"
                    )
            if not set_current_algo_mode(panel, before_mode, emit_signal=False):
                raise ValueError("Cannot restore CV method")
            editor.set_mode(before_mode)
            editor.reset_to_defaults()
            editor.apply_external_params(deepcopy(before))
            if editor.get_mode() != before_mode or editor.get_params() != before:
                raise ValueError("CV rollback postcondition failed")
        except Exception as rollback_error:
            raise RuntimeError(
                f"CV apply failed and rollback could not be verified: {rollback_error}"
            ) from error
        raise ValueError(
            "CV apply failed; previous parameters were restored"
        ) from error
    finally:
        blocker.unblock()
        if panel.panel_role == CVPanelRole.PRESENTATION_FULL_IMAGE:
            # Its owner connects this signal to local mode visibility and state.
            panel.mode_box.currentIndexChanged.emit(panel.mode_box.currentIndex())
        else:
            update_visible_groups_for_mode(panel)
    return {"mode": prepared["mode"], "params": actual, "verified": True}
