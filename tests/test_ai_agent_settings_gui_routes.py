from __future__ import annotations

import os
from dataclasses import replace
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.history import AgentHistoryStore, load_recent_history
from settings_core.issues import (
    SettingsIssue,
    SettingsIssueSeverity,
    get_settings_issue_reporter,
)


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


def test_settings_dependencies_explain_registry():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())

    result = runtime.preview_action(ActionRequest(kind="settings.explain_registry"))

    assert result.status.value == "preview"
    registry = result.preview_payload["registry"]
    assert registry["provider_count"] > 0
    assert registry["spec_count"] > 0
    assert registry["owners"]["ai_agent"] > 0
    assert result.preview_payload["context_summary"]["spec_count"] == registry["spec_count"]


def test_settings_dependencies_explain_key_redacts_secret_values():
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager({"voice_recognition.yandex.api_key": "secret"})
    )

    result = runtime.preview_action(
        ActionRequest(
            kind="settings.explain_key",
            input_payload={"key": "voice_recognition.yandex.api_key"},
        )
    )

    assert result.status.value == "preview"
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
        runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())

        result = runtime.preview_action(
            ActionRequest(
                kind="settings.explain_issue",
                input_payload={"key": "ai_agent.enabled"},
            )
        )

        assert result.status.value == "preview"
        assert result.preview_payload["issue_count"] == 1
        assert result.preview_payload["latest_issue"]["key"] == "ai_agent.enabled"
        assert result.preview_payload["latest_issue"]["fallback_value"] is True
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

    assert result.status.value == "preview"
    assert result.preview_payload["query"] == "LLM"
    assert result.preview_payload["match_count"] > 0
    assert result.preview_payload["matches"][0]["page_index"] >= 0
    assert result.preview_payload["context_summary"]["top_display_page"]


def test_settings_dependencies_explain_current_page_reads_attached_window(monkeypatch):
    from ai_agent.adapters import settings_dependencies as settings_dependencies_adapter_module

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

    assert preview.status.value == "preview"
    assert preview.preview_payload["page_index"] == 1
    assert preview.preview_payload["display_page"] == "Подключения к моделям"
    assert preview.preview_payload["nav_label"] == "Подключения к моделям"
    assert preview.preview_payload["widget_object_name"] == "llm_settings_tab"
    assert applied.status.value == "applied"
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
        ActionRequest(kind="settings.open_page", input_payload={"page": "2"}, preview_token=preview.preview_token)
    )

    assert preview.status.value == "preview"
    assert result.status.value == "applied"
    assert host.selected_pages == [2]
    assert result.output_payload["page_index"] == 2


def test_runtime_routes_settings_current_page_without_llm(monkeypatch, tmp_path):
    from ai_agent.adapters import settings_dependencies as settings_dependencies_adapter_module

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
        lambda page_index: [{"display_page": "Подключения к моделям", "page_name": "LLM"}],
    )
    llm_widget = QWidget()
    llm_widget.setObjectName("llm_settings_tab")
    host_main_window = SimpleNamespace(
        pages=_FakePages(),
        nav_list=_FakeNavList(),
        _page_widgets=(QWidget(), llm_widget),
    )
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(),
        history_store=AgentHistoryStore(
            history_path=tmp_path / "history.jsonl",
            mirror_project_history=False,
        ),
    )
    runtime.attach("main_window", host_main_window)
    context = AgentContextSnapshot(source="settings", competence="settings_dependencies")

    response = runtime.accept_user_task(
        "объясни текущую страницу настроек",
        source="settings",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.settings.current_page"
    assert response.diagnostics["status"] == "preview"
    rows = load_recent_history(tmp_path / "history.jsonl")
    assert rows[0]["action_kind"] == "gui.explain_current_page"


def test_runtime_routes_settings_registry_without_llm():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    context = AgentContextSnapshot(source="settings", competence="settings_dependencies")

    response = runtime.accept_user_task(
        "объясни settings registry",
        source="settings",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.settings.explain_registry"
    assert response.diagnostics["status"] == "preview"
    assert "registry" in response.answer.lower()


def test_runtime_routes_settings_search_to_proposed_action(tmp_path):
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(),
        history_store=AgentHistoryStore(
            history_path=tmp_path / "history.jsonl",
            mirror_project_history=False,
        ),
    )
    context = AgentContextSnapshot(source="settings", competence="settings_dependencies")

    response = runtime.accept_user_task(
        "найди llm в настройках",
        source="settings",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.settings.search_pages_suggested"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "settings.search_pages"
    assert response.proposed_actions[0].input_payload == {"query": "llm"}


def test_runtime_routes_settings_open_page_to_proposed_action():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager({"ai_agent.enabled": True}))
    host = SimpleNamespace(
        _page_widgets=[QWidget(), QWidget(), QWidget()],
        _select_page_index=lambda index: None,
    )
    runtime.attach("settings_main_window", host)
    context = AgentContextSnapshot(source="settings", competence="settings_dependencies")

    response = runtime.accept_user_task(
        "открой 2",
        source="settings",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.settings.open_page_suggested"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "settings.open_page"
    assert response.proposed_actions[0].input_payload == {"page": "2"}


def test_settings_open_page_query_routes_to_stable_nested_section_and_numeric_to_stack():
    class SettingsHost:
        def __init__(self):
            self.selected_pages = []
            self.search_pages = []
            self._page_widgets = [QWidget(), QWidget(), QWidget()]

        def _select_page_index(self, index):
            self.selected_pages.append(index)

        def _select_search_page(self, page_id):
            self.search_pages.append(page_id)

    host = SettingsHost()
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager({
        "ai_agent.enabled": True,
    }))
    runtime.attach("settings_main_window", host)
    query = ActionRequest(kind="settings.open_page", input_payload={"query": "Навыки агентов"})
    preview = runtime.preview_action(query)
    assert preview.status.value == "preview"
    assert preview.preview_payload["page_index"] == 17
    assert preview.preview_payload["display_page"] == "Агенты > Навыки"
    assert host.search_pages == host.selected_pages == []
    result = runtime.apply_action(replace(query, preview_token=preview.preview_token))
    assert result.status.value == "applied"
    assert host.search_pages == [17]
    assert host.selected_pages == []
    numeric = ActionRequest(
        kind="settings.open_page", input_payload={"page": "2", "query": "Навыки агентов"}
    )
    preview = runtime.preview_action(numeric)
    result = runtime.apply_action(replace(numeric, preview_token=preview.preview_token))
    assert result.status.value == "applied"
    assert host.selected_pages == [2]
    assert host.search_pages == [17]


def test_settings_open_page_query_rejects_a_host_without_search_routing():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager({
        "ai_agent.enabled": True,
    }))
    runtime.attach("settings_main_window", SimpleNamespace(_select_page_index=lambda index: None))
    result = runtime.preview_action(ActionRequest(
        kind="settings.open_page", input_payload={"query": "Навыки агентов"}
    ))
    assert result.status.value == "blocked"
    assert result.output_payload["reason"] == "missing_select_search_page"
