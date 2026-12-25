"""Typed, runtime-owned preferences for Application Test Lab model limits."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from settings_core import (
    JsonSettingsStore,
    SettingSpec,
    SettingsProvider,
    SettingsRegistry,
    SettingsScope,
    SettingsService,
)
from utils.app_paths import get_runtime_file

from .model_budget import ModelLimits


MODEL_LIMITS_KEY = "local_state.application_test_lab.model_limits"


def _default_document() -> dict:
    return asdict(ModelLimits())


def _valid_document(value) -> bool:
    if not isinstance(value, dict):
        return False
    try:
        ModelLimits.from_document(value)
    except (TypeError, ValueError):
        return False
    return True


def get_model_preferences_provider() -> SettingsProvider:
    return SettingsProvider(
        owner="application_test_lab",
        specs=(
            SettingSpec(
                key=MODEL_LIMITS_KEY,
                value_type=dict,
                default_factory=_default_document,
                validator=_valid_document,
                scope=SettingsScope.LOCAL_STATE,
                owner="application_test_lab",
                description="Default local model-expense limits for new Application Test Lab plans.",
            ),
        ),
    )


def get_model_preferences_path() -> Path:
    return get_runtime_file("local_state", "application_test_lab_model_limits.json")


class ModelLimitsPreferences:
    """Own the persistent default used when the Test Lab window is created."""

    def __init__(self, path: Path | None = None, *, issue_reporter=None) -> None:
        registry = SettingsRegistry()
        registry.register_provider(get_model_preferences_provider())
        self.service = SettingsService(
            registry,
            JsonSettingsStore(path or get_model_preferences_path()),
            issue_reporter=issue_reporter,
        )
        self._migrate_daily_default()
        self._saved = self.load()

    def _migrate_daily_default(self) -> None:
        document = self.service.get(MODEL_LIMITS_KEY)
        if ("daily_tokens" not in document
                and document.get("window_tokens") == 5_000_000
                and document.get("window_seconds") == 900):
            # Replace only the former standard pair in panel preferences.
            # Explicit RunPlan documents never pass through this migration.
            self.service.set(MODEL_LIMITS_KEY, dict(
                document, daily_tokens=ModelLimits().daily_tokens, window_tokens=0))

    def load(self) -> ModelLimits:
        return ModelLimits.from_document(self.service.get(MODEL_LIMITS_KEY))

    def save(self, limits: ModelLimits) -> None:
        validated = limits.validated()
        if validated == self._saved:
            return
        self.service.set(MODEL_LIMITS_KEY, asdict(validated))
        self._saved = validated
