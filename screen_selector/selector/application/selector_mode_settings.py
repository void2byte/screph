from __future__ import annotations

import logging
from typing import Any

from .selector_mode import SelectorMode, parse_selector_mode

logger = logging.getLogger(__name__)

SELECTOR_APP_MODE_KEY = "selector.app_mode"


def selector_mode_from_settings(
    settings_manager: Any,
    *,
    context: str,
) -> SelectorMode:
    if settings_manager is None:
        logger.error(
            "Selector mode settings backend is unavailable context=%s.",
            context,
        )
        raise RuntimeError("selector_mode_settings_backend_missing")
    value = settings_manager.get_setting(
        SELECTOR_APP_MODE_KEY,
        SelectorMode.GENERAL.value,
        expected_type=str,
    )
    try:
        return parse_selector_mode(value)
    except ValueError:
        logger.exception(
            "Invalid selector mode setting context=%s value=%r.",
            context,
            value,
        )
        raise


def persist_selector_mode(settings_manager: Any, mode: SelectorMode) -> None:
    if settings_manager is None:
        raise RuntimeError("selector_mode_settings_backend_missing")
    result = settings_manager.set_setting(SELECTOR_APP_MODE_KEY, mode.value)
    if result is False:
        raise RuntimeError("selector_mode_settings_write_rejected")
