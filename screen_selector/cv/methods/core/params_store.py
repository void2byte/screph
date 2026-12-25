from __future__ import annotations

from typing import Any, Dict

from ...app_mode import AppMode, parse_app_mode

from screen_selector.cv.panel.settings_access import (
    load_cv_panel_method_params_for_panel,
    save_cv_panel_method_params_for_panel,
)


def _method_params_key(mode: str, cv_mode: AppMode | str) -> str:
    method_key = str(mode or "").strip()
    if not method_key:
        return ""
    return f"{parse_app_mode(cv_mode).value}:{method_key}"


def load_method_params(
    panel,
    mode: str,
    *,
    cv_mode: AppMode | str,
) -> Dict[str, Any]:
    key = _method_params_key(mode, cv_mode)
    if not key:
        return {}
    from ...pipeline.authoring_scope import active_trial_scope
    scope = active_trial_scope(panel)
    if scope is not None:
        return scope.load_method_params(key)
    try:
        mem = getattr(panel, "_method_params_by_mode", None)
        if isinstance(mem, dict) and isinstance(mem.get(key), dict):
            return dict(mem.get(key) or {})
    except Exception:
        pass
    stored = load_cv_panel_method_params_for_panel(panel, key)
    if not stored and str(mode).startswith("custom-method:"):
        from ...programmable.library import ProgrammableOperationLibrary
        stored = ProgrammableOperationLibrary().load(mode).params
    return stored


def save_method_params(
    panel,
    mode: str,
    params: Dict[str, Any],
    *,
    cv_mode: AppMode | str,
) -> None:
    key = _method_params_key(mode, cv_mode)
    if not key:
        return
    data = dict(params or {})
    from ...pipeline.authoring_scope import active_trial_scope
    scope = active_trial_scope(panel)
    if scope is not None:
        scope.save_method_params(key, data)
        return
    try:
        mem = getattr(panel, "_method_params_by_mode", None)
        if not isinstance(mem, dict):
            mem = {}
            setattr(panel, "_method_params_by_mode", mem)
        mem[key] = dict(data)
    except Exception:
        pass
    save_cv_panel_method_params_for_panel(panel, key, data)
