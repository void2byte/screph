from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.contracts import ActionStatus


from tests.platform_action_helpers import apply_previewed
from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = {"ai_agent.enabled": True, "ai_agent.workspace.enabled": True, **dict(values or {})}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


class _FakeDocPage:
    def __init__(self, key: str, title: str, html: str, sections=None):
        self.key = key
        self._title = title
        self.html = html
        self.sections = list(sections or [])

    def title_for_language(self, language: str) -> str:
        return self._title


class _FakeDocSection:
    def __init__(self, anchor: str, title: str):
        self.anchor = anchor
        self._title = title

    def title_for_language(self, language: str) -> str:
        return self._title


class _FakeDocumentationTab:
    def __init__(self):
        self.open_calls = []

    def _open_target(self, page_key, anchor, sync_tree=True):
        self.open_calls.append((page_key, anchor, sync_tree))


def _host_with_docs():
    tab = _FakeDocumentationTab()
    return SimpleNamespace(
        documentation_tab=tab,
        _page_widgets=[object(), tab],
        _select_page_index=lambda index: None,
    )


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


def test_runtime_routes_docs_summarize_page_without_llm(monkeypatch):
    from gui.docs import data as docs_data

    page = _FakeDocPage(
        "user_manual",
        "User Manual",
        "<h1>User Manual</h1><p>How to use Screph Code safely.</p>",
        sections=[_FakeDocSection("intro", "Intro")],
    )
    monkeypatch.setattr(docs_data, "normalize_doc_target", lambda doc_id, anchor=None: (doc_id, anchor))
    monkeypatch.setattr(docs_data, "get_doc_page", lambda key: page)
    monkeypatch.setattr(docs_data, "filter_html_for_language", lambda html, language: html)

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


def test_runtime_routes_docs_open_page_to_proposed_action():
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager({"language": "en_US"})
    )
    context = AgentContextSnapshot(source="docs", competence="crash_support")

    response = runtime.accept_user_task(
        "open page user_manual",
        source="docs",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.docs.open_page_suggested"
    assert response.diagnostics["status"] == "preview"
    assert response.proposed_actions[0].kind == "docs.open_page"
    assert response.proposed_actions[0].input_payload == {"doc_id": "user_manual"}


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
    monkeypatch.setattr(crash_reporting, "get_saved_crash_reports", lambda exclude_current=True: [report])
    monkeypatch.setattr(crash_reporting, "is_actionable_saved_crash_report", lambda candidate: candidate is report)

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


def test_runtime_open_doc_preview_and_apply(monkeypatch):
    from gui.docs import data as docs_data

    page = _FakeDocPage(
        "user_manual",
        "User Manual",
        "<h1>User Manual</h1>",
        sections=[_FakeDocSection("capture", "Capture")],
    )
    monkeypatch.setattr(docs_data, "normalize_doc_target", lambda doc_id, anchor=None: (doc_id, anchor or "capture"))
    monkeypatch.setattr(docs_data, "get_doc_page", lambda key: page)

    host = _host_with_docs()
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager({"language": "en_US"})
    )
    runtime.attach("settings_main_window", host)

    preview = runtime.preview_action(
        ActionRequest(kind="i18n_docs.open_doc", input_payload={"doc_id": "user_manual"})
    )
    applied = apply_previewed(runtime,
        ActionRequest(kind="i18n_docs.open_doc", input_payload={"doc_id": "user_manual"})
    )

    assert preview.status is ActionStatus.PREVIEW
    assert preview.preview_payload["page_key"] == "user_manual"
    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["page_key"] == "user_manual"
    assert host.documentation_tab.open_calls == [("user_manual", "capture", True)]


def test_runtime_support_diagnostics_bundle_preview_and_apply(monkeypatch, tmp_path: Path):
    from utils import crash_reporting

    bundle_path = tmp_path / "diagnostics.zip"
    monkeypatch.setattr(
        crash_reporting,
        "get_diagnostics_manifest",
        lambda: [
            SimpleNamespace(
                source_path=str(tmp_path / "app.log"),
                archive_path="logs/app.log",
                size_bytes=42,
            )
        ],
    )
    monkeypatch.setattr(
        crash_reporting,
        "export_diagnostics_bundle",
        lambda destination=None: bundle_path,
    )
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {"ai_agent.policy.support_prepare_diagnostics_enabled": True}
        )
    )

    preview = runtime.preview_action(ActionRequest(kind="support.prepare_diagnostics_bundle"))
    applied = apply_previewed(runtime,
        ActionRequest(kind="support.prepare_diagnostics_bundle", confirmed=True)
    )

    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    assert preview.preview_payload["entry_count"] == 1
    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["bundle_path"] == str(bundle_path)
