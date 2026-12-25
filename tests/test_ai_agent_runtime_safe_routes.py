from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from ai_agent import AIAgentRuntime, AgentContextSnapshot
from ai_agent.history import AgentHistoryStore, load_recent_history


from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = {"ai_agent.enabled": True, "ai_agent.workspace.enabled": True, **dict(values or {})}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


def _history_store(tmp_path: Path) -> AgentHistoryStore:
    return AgentHistoryStore(
        history_path=tmp_path / "history.jsonl",
        mirror_project_history=False,
    )


def _host_with_page(attr_name: str):
    page = SimpleNamespace(support_available=True, open_section=lambda section: True)
    return SimpleNamespace(
        **{
            attr_name: page,
            "_page_widgets": [object(), page],
            "_select_page_index": lambda index: None,
        }
    )


def test_runtime_routes_i18n_language_state_without_llm(tmp_path: Path):
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager({"language": "en_US"}),
        history_store=_history_store(tmp_path),
    )
    context = AgentContextSnapshot(source="i18n", competence="crash_support")

    response = runtime.accept_user_task(
        "объясни какой сейчас язык интерфейса",
        source="i18n",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.i18n.explain_language_state"
    assert response.diagnostics["status"] == "preview"
    rows = load_recent_history(tmp_path / "history.jsonl")
    assert rows[0]["action_kind"] == "i18n.explain_language_state"


def test_runtime_routes_docs_search_to_proposed_action():
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager({"language": "en_US"})
    )
    context = AgentContextSnapshot(source="docs", competence="crash_support")

    response = runtime.accept_user_task(
        "найди codegen в документации",
        source="docs",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.docs.search_suggested"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "docs.search"
    assert response.proposed_actions[0].input_payload == {"query": "codegen"}


def test_runtime_routes_i18n_explain_untranslated_text_without_llm():
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager({"language": "en_US"})
    )
    context = AgentContextSnapshot(source="i18n", competence="crash_support")

    response = runtime.accept_user_task(
        "объясни непереведенную строку Настройки",
        source="i18n",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.i18n.explain_untranslated_text"
    assert response.diagnostics["status"] == "preview"
    assert "translation tooling" in response.answer.lower()


def test_runtime_routes_docs_summarize_page_without_llm():
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager({"language": "en_US"})
    )
    context = AgentContextSnapshot(source="docs", competence="crash_support")

    response = runtime.accept_user_task(
        "сделай summary user_manual",
        source="docs",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.docs.summarize_page"
    assert response.diagnostics["status"] == "preview"
    assert "user manual" in response.answer.lower() or "user_manual" in response.answer.lower()


def test_runtime_routes_open_language_settings_to_proposed_action():
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager({"language": "en_US"})
    )
    runtime.attach("settings_main_window", _host_with_page("settings_tab"))
    context = AgentContextSnapshot(source="docs", competence="crash_support")

    response = runtime.accept_user_task(
        "открой настройки языка",
        source="docs",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.i18n.open_language_settings_suggested"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "settings.open_language_page"


def test_runtime_routes_i18n_docs_open_doc_alias_to_proposed_action():
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager({"language": "en_US"})
    )
    context = AgentContextSnapshot(source="docs", competence="crash_support")

    response = runtime.accept_user_task(
        "open doc user_manual",
        source="docs",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.i18n_docs.open_doc_suggested"
    assert response.diagnostics["status"] == "preview"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "i18n_docs.open_doc"
    assert response.proposed_actions[0].input_payload == {"doc_id": "user_manual"}


def test_runtime_routes_account_state_without_llm():
    account_widget = SimpleNamespace(
        _account_data={"status": "ok"},
        device_group=SimpleNamespace(isVisible=lambda: False),
        auth_manager=SimpleNamespace(
            is_logged_in=lambda: True,
            get_callback_url=lambda: "http://127.0.0.1:8765/auth/callback",
        ),
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach(
        "settings_main_window",
        SimpleNamespace(account_widget=account_widget),
    )
    context = AgentContextSnapshot(source="account", competence="crash_support")

    response = runtime.accept_user_task(
        "объясни состояние аккаунта",
        source="account",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.account.explain_state"
    assert response.diagnostics["status"] == "preview"
    assert "logged_in=True" in response.answer


def test_runtime_routes_crash_report_explain_without_llm(monkeypatch, tmp_path: Path):
    from utils import crash_reporting

    report = SimpleNamespace(
        report_dir=tmp_path / "report",
        session_id="session-1",
        state="python_exception",
        updated_at="2026-06-18T10:00:00Z",
        exception_type="ValueError",
        exception_message="broken",
        has_exception_details=True,
        has_faulthandler_log=False,
        is_current_session=False,
    )
    monkeypatch.setattr(crash_reporting, "get_latest_saved_crash_report", lambda: report)
    monkeypatch.setattr(
        crash_reporting,
        "get_saved_crash_reports",
        lambda exclude_current=True: [report],
    )
    monkeypatch.setattr(
        crash_reporting,
        "is_actionable_saved_crash_report",
        lambda candidate: candidate is report,
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    context = AgentContextSnapshot(source="crash", competence="crash_support")

    response = runtime.accept_user_task(
        "объясни последний crash report",
        source="crash",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.crash.explain_latest_report"
    assert response.diagnostics["status"] == "preview"
    assert "Latest crash report" in response.answer


def test_runtime_routes_updates_open_settings_to_proposed_action():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("settings_main_window", _host_with_page("account_page"))
    context = AgentContextSnapshot(source="updates", competence="updates")

    response = runtime.accept_user_task(
        "открой настройки обновлений",
        source="updates",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.updates.open_settings_suggested"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "updates.open_settings"


def test_runtime_routes_support_open_chat_to_proposed_action():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("settings_main_window", _host_with_page("account_page"))
    context = AgentContextSnapshot(source="support", competence="crash_support")

    response = runtime.accept_user_task(
        "открой чат поддержки",
        source="support",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.support.open_chat_suggested"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "support.open_chat"
