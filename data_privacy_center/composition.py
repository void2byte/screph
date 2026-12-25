"""Default Data & Privacy Center inventory and owner-cleanup composition."""

from __future__ import annotations

from runtime.agent_hosts.codex.privacy import build_codex_data_provider
from runtime.agent_hosts.opencodex.privacy import build_opencodex_data_provider
from runtime.program_changes_privacy import build_program_changes_data_provider
from voice_control.privacy import build_voice_usage_data_provider
from feedback.privacy import build_feedback_data_provider
from settings_modules.history_data import build_settings_history_data_provider
from camera_calibration.privacy import build_camera_calibration_data_provider
from application_plugins.privacy import build_plugin_preferences_data_provider

from .providers import (
    build_action_recordings_data_provider,
    build_agent_data_provider,
    build_capture_data_provider,
    build_cv_results_data_provider,
    build_diagnostics_data_provider,
    build_handoff_data_provider,
    build_llm_usage_data_provider,
    build_project_storage_data_provider,
    build_runtime_assets_data_provider,
)
from .registry import DataProviderRegistry
from .policy_store import RetentionPolicyStore
from .receipt_store import CleanupReceiptStore
from .service import DataPrivacyService


def build_default_data_privacy_service(*, project_entries=()) -> DataPrivacyService:
    registry = DataProviderRegistry()
    registry.register(build_agent_data_provider())
    registry.register(build_settings_history_data_provider())
    registry.register(build_plugin_preferences_data_provider())
    registry.register(build_codex_data_provider())
    registry.register(build_opencodex_data_provider())
    registry.register(build_cv_results_data_provider())
    registry.register(build_capture_data_provider())
    registry.register(build_camera_calibration_data_provider())
    registry.register(build_llm_usage_data_provider())
    registry.register(build_voice_usage_data_provider())
    registry.register(build_feedback_data_provider())
    registry.register(build_program_changes_data_provider())
    registry.register(build_diagnostics_data_provider())
    registry.register(build_handoff_data_provider())
    registry.register(build_action_recordings_data_provider())
    registry.register(build_runtime_assets_data_provider())
    registry.register(build_project_storage_data_provider())
    if project_entries:
        from .providers.project import build_project_data_provider

        registry.register(build_project_data_provider(project_entries))
    return DataPrivacyService(
        registry,
        policy_store=RetentionPolicyStore(),
        receipt_store=CleanupReceiptStore(),
    )


__all__ = ["build_default_data_privacy_service"]
