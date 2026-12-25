"""Panel projection of saved methods without dynamic registry implementations."""
from __future__ import annotations

import copy
import re


def method_for_preset_key(key, *, cv_mode):
    if not re.fullmatch(r"custom-method:(python_code|ai_request):[a-f0-9]{24}", str(key)):
        return None
    from ..methods.core.registry import active_method_registry
    kind = str(key).split(":")[1]
    base = active_method_registry().get_method_by_step_type(kind, cv_mode=cv_mode)
    if base is None:
        return None
    method = copy.copy(base)
    method.name = str(key)
    return method


def save_method_for_panel(panel, title, kind, params):
    from .library import ProgrammableOperationLibrary
    preset = ProgrammableOperationLibrary().save(title, kind, params)
    if panel is not None and getattr(panel, "single_method_box", None) is not None:
        from ..panel.method_catalog import refresh_single_method_catalog
        refresh_single_method_catalog(panel)
    return preset
