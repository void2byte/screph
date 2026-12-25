"""Small UI helpers for CV runtime dependency repair actions."""

from __future__ import annotations

import logging
from typing import Any


logger = logging.getLogger(__name__)


def open_runtime_dependency_settings_from_panel(
    panel: Any,
    component_id: str,
    *,
    fallback_settings_key: str = "",
) -> bool:
    """Open the shared runtime dependency tab from a CV panel-owned dialog."""
    candidates = []
    for candidate in (
        getattr(panel, "mw", None),
        getattr(panel, "main_window", None),
        panel.window() if panel is not None and hasattr(panel, "window") else None,
    ):
        if candidate is not None and candidate not in candidates:
            candidates.append(candidate)

    for candidate in candidates:
        opener = getattr(candidate, "open_runtime_dependencies_settings", None)
        if callable(opener):
            opener(component_id)
            return True

    if fallback_settings_key:
        for candidate in candidates:
            opener = getattr(candidate, "open_settings_tab", None)
            if callable(opener):
                opener(fallback_settings_key)
                return True

    logger.error(
        "Could not open runtime dependency settings for component %s from panel %r",
        component_id,
        panel,
    )
    return False
