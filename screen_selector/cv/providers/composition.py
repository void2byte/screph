"""Mode-scoped optional composition for temporal provider registries."""
from __future__ import annotations

import logging
from screen_selector.cv.app_mode import AppMode, parse_app_mode
from .registry import TemporalProviderRegistry, build_default_temporal_provider_registry

logger = logging.getLogger(__name__)


def build_temporal_provider_registry(cv_mode: object, *, sequence_model_environment=None) -> TemporalProviderRegistry:
    from mode_plugins.catalog import get_registry

    mode = parse_app_mode(cv_mode)
    plugins = get_registry()
    active = plugins.mode(mode.value)
    specs = plugins.modes() if mode is AppMode.GENERAL else (active,)
    registry = build_default_temporal_provider_registry(sequence_model_environment=sequence_model_environment)
    for spec in specs:
        if spec.temporal_providers is None:
            continue
        # A missing optional contribution in General must not break core
        # temporal providers. A requested domain fails visibly on its own path.
        try:
            spec.temporal_providers(registry)
        except (ImportError, ModuleNotFoundError):
            if mode is not AppMode.GENERAL:
                raise
            logger.exception("Optional temporal contribution unavailable plugin=%s", spec.id)
    return registry


__all__ = ["build_temporal_provider_registry"]
