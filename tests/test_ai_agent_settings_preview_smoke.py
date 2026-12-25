from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget

from ai_agent import AIAgentRuntime, ActionRequest, build_default_action_registry
from ai_agent.adapters import settings_dependencies as settings_dependencies_adapter_module
from ai_agent.contracts import ActionStatus
from ai_agent.adapters.runtime_dependencies import RuntimeDependenciesAgentAdapter
from settings_core.issues import (
    SettingsIssue,
    SettingsIssueSeverity,
    get_settings_issue_reporter,
)
from settings_modules.settings_registry import build_settings_registry, provider_defaults
from tests.test_ai_agent_runtime_dependencies_live import _FakeRuntimeDependencyService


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


def test_ai_agent_provider_defaults_are_registered():
    registry = build_settings_registry()

    assert registry.get("ai_agent.enabled") is not None
    assert registry.get("ai_agent.activation_mode").choices == (
        "proactive",
        "button_only",
    )

    defaults = provider_defaults(registry)
    assert defaults["ai_agent"]["enabled"] is False
    assert defaults["ai_agent"]["activation_mode"] == "button_only"
    assert defaults["ai_agent"]["proactive"]["min_priority"] == 50
    assert defaults["ai_agent"]["proactive"]["cooldown_seconds"] == 30
    assert defaults["ai_agent"]["proactive"]["snooze_minutes"] == 10
    assert defaults["ai_agent"]["proactive"]["repeat_escalation_count"] == 3
    assert defaults["ai_agent"]["proactive"]["repeat_priority_boost"] == 15
    assert registry.get("ai_agent.proactive.min_priority").validator(50) is True
    assert registry.get("ai_agent.proactive.min_priority").validator(101) is False
    assert registry.get("ai_agent.proactive.cooldown_seconds").validator(30) is True
    assert registry.get("ai_agent.proactive.cooldown_seconds").validator(0) is False
    assert registry.get("ai_agent.proactive.snooze_minutes").validator(10) is True
    assert registry.get("ai_agent.proactive.snooze_minutes").validator(0) is False
    assert (
        registry.get("ai_agent.proactive.repeat_escalation_count").validator(3)
        is True
    )
    assert (
        registry.get("ai_agent.proactive.repeat_escalation_count").validator(0)
        is False
    )
    assert (
        registry.get("ai_agent.proactive.repeat_priority_boost").validator(15)
        is True
    )
    assert (
        registry.get("ai_agent.proactive.repeat_priority_boost").validator(101)
        is False
    )
    assert defaults["ai_agent"]["context"]["default_payload_mode"] == "text_only"
    assert defaults["ai_agent"]["context"]["attachment_retention_mode"] == "metadata_only"
    assert defaults["ai_agent"]["policy"]["codegen_review_enabled"] is True
    assert defaults["ai_agent"]["policy"]["automation_execution_enabled"] is True
    assert defaults["ai_agent"]["policy"]["cv_mode_plan_mutation_enabled"] is True
    assert defaults["ai_agent"]["policy"]["cv_mode_review_enabled"] is True
    assert defaults["ai_agent"]["policy"]["cv_mode_export_enabled"] is True


def test_settings_dependencies_explain_registry():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())

    result = runtime.preview_action(ActionRequest(kind="settings.explain_registry"))

    assert result.status is ActionStatus.PREVIEW
    registry = result.preview_payload["registry"]
    assert registry["provider_count"] > 0
    assert registry["spec_count"] > 0
    assert registry["owners"]["ai_agent"] > 0
    assert result.preview_payload["context_summary"]["spec_count"] == registry["spec_count"]


def test_settings_dependencies_explain_key_redacts_secret_values():
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {"voice_recognition.yandex.api_key": "secret"}
        )
    )

    result = runtime.preview_action(
        ActionRequest(
            kind="settings.explain_key",
            input_payload={"key": "voice_recognition.yandex.api_key"},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["setting"]["redact"] is True
    assert result.preview_payload["value"]["current"] == "***"
    assert result.preview_payload["context_summary"]["is_redacted"] is True


def test_settings_dependencies_explain_issue_filters_reported_issues():
    reporter = get_settings_issue_reporter()
    reporter.clear()
    try:
        reporter.report(
            SettingsIssue(
                key="ai_agent.enabled",
                owner="ai_agent",
                severity=SettingsIssueSeverity.ERROR,
                reason="SettingsValidationError",
                message="Invalid setting value. Default value is in use.",
                details="ai_agent.enabled must be bool",
                fallback_value=True,
            )
        )
        reporter.report(
            SettingsIssue(
                key="voice_recognition.yandex.api_key",
                owner="voice_control",
                severity=SettingsIssueSeverity.WARNING,
                reason="missing_secret",
                message="Yandex API key is not configured.",
                fallback_value="secret",
            )
        )
        runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())

        result = runtime.preview_action(
            ActionRequest(
                kind="settings.explain_issue",
                input_payload={"key": "ai_agent.enabled"},
            )
        )

        assert result.status is ActionStatus.PREVIEW
        assert result.preview_payload["issue_count"] == 1
        assert result.preview_payload["latest_issue"]["key"] == "ai_agent.enabled"
        assert result.preview_payload["latest_issue"]["fallback_value"] == "***"
        assert result.preview_payload["severity_counts"] == {"error": 1}
        assert result.preview_payload["context_summary"]["latest_issue_reason"] == (
            "SettingsValidationError"
        )
    finally:
        reporter.clear()


def test_settings_dependencies_search_pages_uses_existing_search_index():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())

    result = runtime.preview_action(
        ActionRequest(
            kind="settings.search_pages",
            input_payload={"query": "LLM", "limit": 5},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["query"] == "LLM"
    assert result.preview_payload["match_count"] > 0
    assert result.preview_payload["matches"][0]["page_index"] >= 0
    assert result.preview_payload["context_summary"]["top_display_page"]


def test_settings_dependencies_explain_current_page_reads_attached_window(monkeypatch):
    class _FakeItem:
        def text(self):
            return "Подключения к моделям"

    class _FakeNavList:
        def currentItem(self):
            return _FakeItem()

    class _FakePages:
        def currentIndex(self):
            return 1

    monkeypatch.setattr(
        settings_dependencies_adapter_module,
        "_search_hits_for_page",
        lambda page_index: [
            {
                "display_page": "Подключения к моделям",
                "page_name": "LLM Settings",
                "source_text": "Провайдер",
                "translation": "Provider",
                "is_label": True,
            }
        ],
    )
    llm_widget = QWidget()
    llm_widget.setObjectName("llm_settings_tab")
    host_main_window = SimpleNamespace(
        pages=_FakePages(),
        nav_list=_FakeNavList(),
        _page_widgets=(QWidget(), llm_widget, QWidget()),
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("main_window", host_main_window)

    preview = runtime.preview_action(ActionRequest(kind="gui.explain_current_page"))
    applied = runtime.apply_action(ActionRequest(kind="gui.explain_current_page", confirmed=True))

    assert build_default_action_registry().get("gui.explain_current_page")
    assert preview.status is ActionStatus.PREVIEW
    assert preview.preview_payload["page_index"] == 1
    assert preview.preview_payload["display_page"] == "Подключения к моделям"
    assert preview.preview_payload["nav_label"] == "Подключения к моделям"
    assert preview.preview_payload["widget_class"] == "QWidget"
    assert preview.preview_payload["widget_object_name"] == "llm_settings_tab"
    assert preview.preview_payload["search_hits"][0]["source_text"] == "Провайдер"
    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["context_summary"]["page_index"] == 1


def test_settings_dependencies_open_page_applies_with_attached_window():
    class _SettingsHost:
        def __init__(self):
            self.selected_pages = []
            self._page_widgets = [QWidget(), QWidget(), QWidget()]

        def _select_page_index(self, page_index):
            self.selected_pages.append(page_index)

    host = _SettingsHost()
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager({"ai_agent.enabled": True}))
    runtime.attach("settings_main_window", host)

    preview = runtime.preview_action(
        ActionRequest(kind="settings.open_page", input_payload={"page": "2"})
    )
    result = runtime.apply_action(
        ActionRequest(kind="settings.open_page", input_payload={"page": "2"},
                      confirmed=True, preview_token=preview.preview_token)
    )

    assert preview.status is ActionStatus.PREVIEW
    assert result.status is ActionStatus.APPLIED
    assert host.selected_pages == [2]
    assert result.output_payload["page_index"] == 2
    replay = runtime.apply_action(ActionRequest(kind="settings.open_page", input_payload={"page": "2"},
                                               confirmed=True, preview_token=preview.preview_token))
    assert replay.status is ActionStatus.BLOCKED
    assert host.selected_pages == [2]


def test_runtime_dependencies_explain_status_filters_component():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.action_router.adapters["runtime_dependencies"] = (
        RuntimeDependenciesAgentAdapter(
            settings_manager=runtime.settings_manager,
            service=_FakeRuntimeDependencyService(),
        )
    )

    result = runtime.preview_action(
        ActionRequest(
            kind="runtime_dependency.explain_status",
            input_payload={"component_id": "voice.local"},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["context_summary"]["component_count"] == 1
    assert result.preview_payload["components"][0]["id"] == "voice.local"
    assert result.preview_payload["components"][0]["last_error"] == "vosk is missing"
