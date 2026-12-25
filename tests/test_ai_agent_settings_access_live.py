from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget

from ai_agent import AIAgentRuntime, AIAgentSettingsAccess, ActionRequest
from ai_agent.adapters import settings_dependencies as settings_dependencies_adapter_module
from ai_agent.contracts import ActionStatus
from settings_core.issues import get_settings_issue_reporter


_APP = QApplication.instance() or QApplication([])


from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


def test_settings_access_loads_policy_and_activation_mode():
    access = AIAgentSettingsAccess(
        _FakeSettingsManager(
            {
                "ai_agent.activation_mode": "button_only",
                "ai_agent.proactive.min_priority": 80,
                "ai_agent.proactive.cooldown_seconds": 12,
                "ai_agent.proactive.snooze_minutes": 7,
                "ai_agent.proactive.repeat_escalation_count": 4,
                "ai_agent.proactive.repeat_priority_boost": 22,
                "ai_agent.context.allow_images": True,
                "ai_agent.context.allow_artifacts": True,
                "ai_agent.context.require_per_turn_artifact_consent": False,
                "ai_agent.context.attachment_retention_mode": "thumbnails",
                "ai_agent.context.show_redaction_report": False,
                "ai_agent.policy.automation_execution_enabled": True,
                "ai_agent.policy.support_prepare_diagnostics_enabled": False,
                "ai_agent.policy.cv_mode_plan_mutation_enabled": True,
                "ai_agent.policy.cv_mode_review_enabled": True,
                "ai_agent.policy.cv_mode_export_enabled": False,
            }
        )
    )

    settings = access.load()

    assert settings.button_only is True
    assert settings.proactive_enabled is False
    assert settings.proactive_min_priority == 80
    assert settings.proactive_cooldown_seconds == 12
    assert settings.proactive_snooze_minutes == 7
    assert settings.proactive_repeat_escalation_count == 4
    assert settings.proactive_repeat_priority_boost == 22
    assert settings.allow_images is True
    assert settings.allow_artifacts is True
    assert settings.require_artifact_consent is False
    assert settings.attachment_retention_mode == "thumbnails"
    assert settings.show_redaction_report is False
    assert settings.policy.automation_execution_enabled is True
    assert settings.policy.support_prepare_diagnostics_enabled is False
    assert settings.policy.cv_mode_plan_mutation_enabled is True
    assert settings.policy.cv_mode_review_enabled is True
    assert settings.policy.cv_mode_export_enabled is False


def test_settings_access_defaults_to_disabled_button_only_mode():
    settings = AIAgentSettingsAccess(_FakeSettingsManager()).load()

    assert settings.enabled is False
    assert settings.activation_mode == "button_only"
    assert settings.proactive_enabled is False


def test_settings_dependencies_explain_key_reports_invalid_value():
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager({"ai_agent.enabled": "not-bool"})
    )

    result = runtime.preview_action(
        ActionRequest(
            kind="settings.explain_key",
            input_payload={"key": "ai_agent.enabled"},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["value"]["validation_status"] == "invalid"
    assert "must be bool" in result.preview_payload["value"]["validation_error"]


def test_settings_dependencies_explain_key_blocks_unknown_key():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())

    result = runtime.preview_action(
        ActionRequest(
            kind="settings.explain_key",
            input_payload={"key": "missing.setting"},
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.settings.key_unknown"


def test_settings_dependencies_explain_issue_summarizes_empty_reporter():
    reporter = get_settings_issue_reporter()
    reporter.clear()
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())

    result = runtime.preview_action(ActionRequest(kind="settings.explain_issue"))

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["issue_count"] == 0
    assert result.preview_payload["issues"] == []


def test_settings_dependencies_explain_current_page_blocks_without_attached_window():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())

    result = runtime.preview_action(ActionRequest(kind="gui.explain_current_page"))

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.gui.current_page_unavailable"


def test_settings_dependencies_explain_current_page_blocks_attached_non_settings_host():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("main_window", SimpleNamespace())

    result = runtime.preview_action(ActionRequest(kind="gui.explain_current_page"))

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.gui.current_page_unavailable"


def test_settings_dependencies_search_pages_requires_query():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager({"ai_agent.enabled": True}))

    result = runtime.preview_action(ActionRequest(kind="settings.search_pages"))

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.invalid_tool_arguments"


def test_settings_dependencies_open_page_blocks_without_attached_window():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager({"ai_agent.enabled": True}))

    result = runtime.preview_action(
        ActionRequest(
            kind="settings.open_page",
            input_payload={"page": "3"},
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.settings.open_page_unavailable"


def test_settings_dependencies_open_page_blocks_attached_non_settings_host():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager({"ai_agent.enabled": True}))
    runtime.attach("main_window", SimpleNamespace())

    result = runtime.preview_action(
        ActionRequest(kind="settings.open_page", input_payload={"page": "1"})
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.settings.open_page_unavailable"
    assert result.output_payload["reason"] == "missing_select_page_index"


def test_settings_dependencies_open_runtime_dependencies_page_uses_public_method():
    class _SettingsHost:
        def __init__(self):
            self.runtime_components = []

        def open_runtime_dependencies_settings(self, component_id=""):
            self.runtime_components.append(component_id)

    host = _SettingsHost()
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager({"ai_agent.enabled": True}))
    runtime.attach("settings_main_window", host)

    request = ActionRequest(kind="settings.open_page", input_payload={
        "page": "runtime_dependencies", "component_id": "voice.local"})
    preview = runtime.preview_action(request)
    from dataclasses import replace
    result = runtime.apply_action(replace(request, preview_token=preview.preview_token))

    assert result.status is ActionStatus.APPLIED
    assert host.runtime_components == ["voice.local"]
    assert result.output_payload["method_name"] == "open_runtime_dependencies_settings"
