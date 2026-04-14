from __future__ import annotations

from typing import Any, Dict


def _get_settings_manager(panel):
    try:
        mw = getattr(panel, "mw", None)
        return getattr(mw, "settings_manager", None)
    except Exception:
        return None


def load_method_params(panel, mode: str) -> Dict[str, Any]:
    key = str(mode or "").strip()
    if not key:
        return {}
    try:
        mem = getattr(panel, "_method_params_by_mode", None)
        if isinstance(mem, dict) and isinstance(mem.get(key), dict):
            return dict(mem.get(key) or {})
    except Exception:
        pass
    sm = _get_settings_manager(panel)
    if sm:
        try:
            v = sm.get_setting(f"cv_panel.method_params.{key}", {}) or {}
            return dict(v) if isinstance(v, dict) else {}
        except Exception:
            return {}
    return {}


def save_method_params(panel, mode: str, params: Dict[str, Any]) -> None:
    key = str(mode or "").strip()
    if not key:
        return
    data = dict(params or {})
    try:
        mem = getattr(panel, "_method_params_by_mode", None)
        if not isinstance(mem, dict):
            mem = {}
            setattr(panel, "_method_params_by_mode", mem)
        mem[key] = dict(data)
    except Exception:
        pass
    sm = _get_settings_manager(panel)
    if sm:
        try:
            sm.set_setting(f"cv_panel.method_params.{key}", dict(data))
        except Exception:
            pass
