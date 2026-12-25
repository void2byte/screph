from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

from ai_agent import AIAgentRuntime, ActionRequest
from ai_agent.contracts import ActionStatus


from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = {
            "ai_agent.enabled": True,
            **dict(values or {}),
        }

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


def _apply_previewed(runtime, request, preview=None):
    preview = preview if preview is not None else runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW, preview
    assert preview.preview_token
    return runtime.apply_action(replace(
        request, confirmed=True, preview_token=preview.preview_token))


def test_updates_assistant_explains_state_without_launching_manager(monkeypatch):
    from utils import update_service

    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    monkeypatch.setattr(
        update_service,
        "get_update_manager_state",
        lambda: SimpleNamespace(
            version="1.2.3",
            channel="stable",
            update_repository_url="https://example.test/updates/",
            maintenance_tool_path=None,
        ),
    )
    monkeypatch.setattr(
        update_service,
        "check_for_updates",
        lambda timeout_sec=5.0: SimpleNamespace(
            current_version="1.2",
            latest_version="1.3",
            update_repository_url="https://example.test/updates/",
            package_name="com.screph.boteye",
            package_title="Screph",
            prompt_token="1.3",
            is_update_available=True,
            error_message=None,
            checked_successfully=True,
            available_updates=(),
        ),
    )
    monkeypatch.setattr(
        update_service,
        "open_update_manager",
        lambda: (_ for _ in ()).throw(AssertionError("must not launch updater")),
    )

    result = runtime.preview_action(
        ActionRequest(
            kind="updates.explain_check_result",
            input_payload={"run_check": True},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    summary = result.preview_payload["context_summary"]
    assert summary["current_version"] == "1.2.3"
    assert summary["update_available"] is True
    assert result.preview_payload["guardrails"]["starts_maintenance_tool"] is False


def test_updates_assistant_opens_general_settings_updates_group():
    selected = []
    account_page = SimpleNamespace(open_section=lambda section: section == "updates")
    host = SimpleNamespace(
        account_page=account_page,
        _page_widgets=[object(), account_page, object()],
        _select_page_index=lambda index: selected.append(index),
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("settings_main_window", host)

    preview = runtime.preview_action(ActionRequest(kind="updates.open_settings"))
    assert not selected
    applied = _apply_previewed(runtime, ActionRequest(kind="updates.open_settings"), preview)

    assert preview.status is ActionStatus.PREVIEW
    assert preview.preview_payload["target_group"] == "updates_group"
    assert applied.status is ActionStatus.APPLIED
    assert selected == [1]


def test_support_diagnostics_bundle_is_blocked_when_its_policy_gate_is_off():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager(
        {"ai_agent.policy.support_prepare_diagnostics_enabled": False}))

    result = runtime.preview_action(
        ActionRequest(kind="support.prepare_diagnostics_bundle")
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.policy_disabled"
    assert result.output_payload["policy_gate"] == "support_prepare_diagnostics"


def test_support_diagnostics_bundle_previews_and_exports_locally(monkeypatch, tmp_path):
    from utils import crash_reporting

    bundle_path = tmp_path / "diagnostics.zip"
    log_path = tmp_path / "app.log"
    log_path.write_text("controlled diagnostic\n", encoding="utf-8")
    exported = []

    def export(destination=None):
        exported.append(destination)
        with ZipFile(bundle_path, "w") as bundle:
            bundle.write(log_path, "logs/app.log")
        return bundle_path

    monkeypatch.setattr(
        crash_reporting,
        "get_diagnostics_manifest",
        lambda: [
            SimpleNamespace(
                source_path=str(log_path),
                archive_path="logs/app.log",
                size_bytes=log_path.stat().st_size,
            )
        ],
    )
    monkeypatch.setattr(
        crash_reporting,
        "export_diagnostics_bundle",
        export,
    )
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {"ai_agent.policy.support_prepare_diagnostics_enabled": True}
        )
    )

    preview = runtime.preview_action(
        ActionRequest(kind="support.prepare_diagnostics_bundle")
    )
    assert not exported and not bundle_path.exists()
    applied = _apply_previewed(runtime,
        ActionRequest(kind="support.prepare_diagnostics_bundle"), preview)

    assert preview.status is ActionStatus.PREVIEW
    assert preview.preview_payload["entry_count"] == 1
    assert preview.preview_payload["uploads_to_backend"] is False
    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["bundle_path"] == str(bundle_path)
    assert exported == [None]
    with ZipFile(bundle_path) as bundle:
        assert bundle.namelist() == ["logs/app.log"]
        assert bundle.read("logs/app.log") == log_path.read_bytes()


def test_i18n_docs_open_doc_selects_documentation_tab(monkeypatch):
    from gui.docs import data as docs_data

    monkeypatch.setattr(docs_data, "is_codegen_mode_available", lambda: True)
    docs_data.reload_doc_pages()
    anchor = next(
        section.anchor
        for section in docs_data.get_doc_page("user_manual").sections
        if section.title_for_language("en_US") == "Screph Code"
    )
    calls = []

    class _FakeDocumentationTab:
        def _open_target(self, page_key, anchor, *, sync_tree):
            calls.append((page_key, anchor, sync_tree))

    documentation_tab = _FakeDocumentationTab()
    selected = []
    host = SimpleNamespace(
        documentation_tab=documentation_tab,
        _page_widgets=[object(), documentation_tab],
        _select_page_index=lambda index: selected.append(index),
    )
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager({"language": "en_US"})
    )
    runtime.attach("settings_main_window", host)

    try:
        preview = runtime.preview_action(
            ActionRequest(
                kind="i18n_docs.open_doc",
                input_payload={"doc_id": "user_manual", "anchor": anchor},
            )
        )
        assert not calls and not selected
        applied = _apply_previewed(runtime,
            ActionRequest(
                kind="i18n_docs.open_doc",
                input_payload={"doc_id": "user_manual", "anchor": anchor},
            ), preview
        )

        assert preview.status is ActionStatus.PREVIEW
        assert preview.preview_payload["page_key"] == "user_manual"
        assert preview.preview_payload["anchor"] == anchor
        assert preview.preview_payload["language"] == "en_US"
        assert applied.status is ActionStatus.APPLIED
        assert selected == [1]
        assert calls == [("user_manual", anchor, True)]
    finally:
        docs_data.reload_doc_pages()


def test_account_assistant_explains_state_without_tokens():
    account_widget = SimpleNamespace(
        _account_data={
            "logged_in": True,
            "username": "alice",
            "email": "alice@example.test",
            "remaining_minutes": 45,
            "status": "success",
            "access_token": "secret-token",
        },
        device_group=SimpleNamespace(isVisible=lambda: True),
        auth_manager=SimpleNamespace(
            is_logged_in=lambda: True,
            get_callback_url=lambda: "http://127.0.0.1:8765/auth/callback",
        ),
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("settings_main_window", SimpleNamespace(account_widget=account_widget))

    result = runtime.preview_action(ActionRequest(kind="account.explain_state"))

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["context_summary"]["logged_in"] is True
    assert result.preview_payload["context_summary"]["device_flow_visible"] is True
    assert "access_token" not in json.dumps(result.preview_payload)
    assert "secret-token" not in json.dumps(result.preview_payload)


def test_account_and_support_open_existing_pages():
    selected = []
    sections = []
    account_page = SimpleNamespace(support_available=True, open_section=lambda section: sections.append(section) is None)
    host = SimpleNamespace(
        account_page=account_page,
        _page_widgets=[account_page],
        _select_page_index=lambda index: selected.append(index),
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("settings_main_window", host)

    account = _apply_previewed(runtime, ActionRequest(kind="account.open_page"))
    support = _apply_previewed(runtime, ActionRequest(kind="support.open_chat"))

    assert account.status is ActionStatus.APPLIED
    assert support.status is ActionStatus.APPLIED
    assert selected == [0, 0]
    assert sections == ["profile", "support"]


def test_crash_assistant_explains_latest_report(monkeypatch, tmp_path):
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
        lambda value: value is report,
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())

    result = runtime.preview_action(ActionRequest(kind="crash.explain_latest_report"))

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["context_summary"]["latest_session_id"] == "session-1"
    assert result.preview_payload["context_summary"]["latest_exception_type"] == "ValueError"
    assert result.preview_payload["actionable"] is True


def test_crash_assistant_opens_latest_report_folder(monkeypatch, tmp_path):
    from utils import crash_reporting

    report_dir = tmp_path / "report"
    report_dir.mkdir()
    report = SimpleNamespace(report_dir=report_dir, session_id="session-2")
    monkeypatch.setattr(crash_reporting, "get_latest_saved_crash_report", lambda: report)
    opened = []
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    adapter = runtime.action_router.adapters["crash_support"]
    adapter._path_opener = lambda path: opened.append(path) or True

    preview = runtime.preview_action(ActionRequest(kind="crash.open_report_folder"))
    assert not opened
    applied = _apply_previewed(runtime, ActionRequest(kind="crash.open_report_folder"), preview)

    assert preview.status is ActionStatus.PREVIEW
    assert preview.preview_payload["path"] == str(report_dir.resolve())
    assert applied.status is ActionStatus.APPLIED
    assert opened == [report_dir.resolve()]


def test_i18n_assistant_explains_language_state():
    manager = SimpleNamespace(
        get_current_language=lambda: "en_US",
        available_languages={"ru_RU": "Русский", "en_US": "English"},
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("settings_main_window", SimpleNamespace(translation_manager=manager))

    result = runtime.preview_action(ActionRequest(kind="i18n.explain_language_state"))

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["language"] == "en_US"
    assert result.preview_payload["context_summary"]["can_change_language"] is False
    assert result.preview_payload["context_summary"]["available_language_count"] == 2


def test_docs_assistant_explains_current_page():
    documentation_tab = SimpleNamespace(
        _current_page_key="user_manual",
        _current_anchor="codegen-window",
    )
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager({"language": "en_US"})
    )
    runtime.attach(
        "settings_main_window",
        SimpleNamespace(documentation_tab=documentation_tab),
    )

    result = runtime.preview_action(ActionRequest(kind="docs.explain_current_page"))

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["page_key"] == "user_manual"
    assert result.preview_payload["anchor"] == "codegen-window"
    assert result.preview_payload["language"] == "en_US"


def test_docs_assistant_searches_in_app_documentation(monkeypatch):
    from gui.docs import data as docs_data

    monkeypatch.setattr(docs_data, "is_codegen_mode_available", lambda: True)
    docs_data.reload_doc_pages()
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager({"language": "en_US"})
    )

    try:
        result = runtime.preview_action(
            ActionRequest(kind="docs.search", input_payload={"query": "Screph Code"})
        )

        assert result.status is ActionStatus.PREVIEW
        assert result.preview_payload["match_count"] >= 1
        assert any(
            match["page_key"] == "user_manual"
            for match in result.preview_payload["matches"]
        )
    finally:
        docs_data.reload_doc_pages()


def test_account_assistant_explains_auth_error_without_tokens():
    account_widget = SimpleNamespace(
        _account_data={"status": "token_invalid", "access_token": "secret"},
        api_status_label=SimpleNamespace(text=lambda: "Токен недействителен"),
        usage_info_label=SimpleNamespace(text=lambda: "Требуется повторная авторизация"),
        callback_status_label=SimpleNamespace(text=lambda: "Активен"),
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("settings_main_window", SimpleNamespace(account_widget=account_widget))

    result = runtime.preview_action(ActionRequest(kind="account.explain_auth_error"))

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["context_summary"]["status"] == "token_invalid"
    assert result.preview_payload["tokens_redacted"] is True
    assert "secret" not in json.dumps(result.preview_payload, ensure_ascii=False)


def test_support_assistant_explains_local_bundle_requirements(monkeypatch, tmp_path):
    from utils import crash_reporting

    report = SimpleNamespace(report_dir=tmp_path / "report", session_id="session-3")
    monkeypatch.setattr(
        crash_reporting,
        "get_diagnostics_manifest",
        lambda: [
            SimpleNamespace(
                source_path=str(tmp_path / "app.log"),
                archive_path="logs/app.log",
                size_bytes=3,
            )
        ],
    )
    monkeypatch.setattr(crash_reporting, "get_latest_saved_crash_report", lambda: report)
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())

    result = runtime.preview_action(
        ActionRequest(kind="support.explain_local_bundle_requirements")
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["entry_count"] == 1
    assert result.preview_payload["requirements"]["requires_confirmation"] is True
    assert result.preview_payload["requirements"]["uploads_to_backend"] is False


def test_i18n_assistant_explains_untranslated_text_without_tooling():
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager({"language": "en_US"})
    )

    result = runtime.preview_action(
        ActionRequest(
            kind="i18n.explain_untranslated_text",
            input_payload={"query": "Настройки"},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["translation_tooling_started"] is False
    assert result.preview_payload["runtime_untranslated_collector_available"] is False
    assert result.preview_payload["context_summary"]["language"] == "en_US"


def test_docs_assistant_summarizes_page():
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager({"language": "en_US"})
    )

    result = runtime.preview_action(
        ActionRequest(
            kind="docs.summarize_page",
            input_payload={"doc_id": "user_manual"},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["page_key"] == "user_manual"
    assert result.preview_payload["summary"]
    assert result.preview_payload["context_summary"]["section_count"] >= 1


def test_docs_open_page_uses_documentation_tab():
    calls = []

    class _FakeDocumentationTab:
        def _open_target(self, page_key, anchor, *, sync_tree):
            calls.append((page_key, anchor, sync_tree))

    documentation_tab = _FakeDocumentationTab()
    selected = []
    host = SimpleNamespace(
        documentation_tab=documentation_tab,
        _page_widgets=[documentation_tab],
        _select_page_index=lambda index: selected.append(index),
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("settings_main_window", host)

    result = _apply_previewed(runtime,
        ActionRequest(
            kind="docs.open_page",
            input_payload={"doc_id": "user_manual", "anchor": "prompting"},
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert selected == [0]
    assert calls == [("user_manual", "prompting", True)]


def test_i18n_assistant_opens_language_settings_without_changing_language():
    selected = []
    settings_tab = object()
    host = SimpleNamespace(
        settings_tab=settings_tab,
        _page_widgets=[object(), settings_tab],
        _select_page_index=lambda index: selected.append(index),
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("settings_main_window", host)

    result = _apply_previewed(runtime, ActionRequest(kind="settings.open_language_page"))

    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["target_group"] == "language_group"
    assert result.output_payload["context_summary"]["language_changed"] is False
    assert selected == [1]


def test_updates_navigation_requires_current_opt_in_and_one_use_preview():
    selected = []
    account_page = SimpleNamespace(open_section=lambda section: section == "updates")
    host = SimpleNamespace(account_page=account_page, _page_widgets=[account_page],
        _select_page_index=selected.append)
    settings = _FakeSettingsManager()
    runtime = AIAgentRuntime(settings_manager=settings)
    runtime.attach("settings_main_window", host)
    request = ActionRequest(kind="updates.open_settings")
    missing = runtime.apply_action(request)
    assert missing.status is ActionStatus.BLOCKED
    assert missing.error_code == "agent.platform_preview_missing_or_changed"
    assert not selected
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW
    settings.set_setting("ai_agent.enabled", False)
    blocked = runtime.apply_action(replace(request, preview_token=preview.preview_token))
    assert blocked.status is ActionStatus.BLOCKED and blocked.error_code == "agent.disabled"
    assert not selected
    settings.set_setting("ai_agent.enabled", True)
    consumed = runtime.apply_action(replace(request, preview_token=preview.preview_token))
    assert consumed.status is ActionStatus.BLOCKED
    assert consumed.error_code == "agent.platform_preview_missing_or_changed"
    preview = runtime.preview_action(request)
    applied = _apply_previewed(runtime, request, preview)
    assert applied.status is ActionStatus.APPLIED and selected == [0]
    replay = runtime.apply_action(replace(request, preview_token=preview.preview_token))
    assert replay.status is ActionStatus.BLOCKED and selected == [0]
