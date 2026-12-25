"""Shared helpers for model asset verification state updates."""

from __future__ import annotations

import logging
from typing import Any

from vision.model_settings_access import save_model_asset_verification_status


logger = logging.getLogger(__name__)


def persist_model_asset_verification_status(
    settings_manager: Any,
    status: Any,
    *,
    context: str,
    asset_label: str = "",
    log: logging.Logger | None = None,
) -> bool:
    """Persist a ModelAssetStatus and log an explicit failure if it is rejected."""

    ok = save_model_asset_verification_status(
        settings_manager,
        status,
        context=context,
    )
    if ok:
        return True

    family = str(getattr(status, "family", "") or "model")
    asset = str(asset_label or getattr(status, "asset_id", "") or "<unknown>")
    target_log = log or logger
    target_log.error(
        "Failed to persist %s model asset verification during %s for %s",
        family,
        context,
        asset,
    )
    return False


__all__ = ["persist_model_asset_verification_status"]
