"""Application discovery and proposals travel through the existing tool session."""
from dataclasses import replace
import threading
import json
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QWidget, QListWidget, QListWidgetItem
from PySide6.QtCore import QCoreApplication, QEvent, Qt

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.contracts import ActionStatus
from ai_agent.history import AgentHistoryStore
from settings_core import SettingSpec, SettingsRegistry
from settings_core.stores import get_nested, set_nested
from ui_common.application_surfaces import application_surface_registry
from tests.test_ai_agent_request_execution import provider as provider_fixture

provider = provider_fixture


class Settings:
    def __init__(self):
        self.settings = {"ai_agent": {"enabled": True}, "ui": {"scale": 100}}
        self._save_lock = threading.RLock()
        self._settings_registry = SettingsRegistry()
        self._settings_registry.register(SettingSpec("ui.scale", value_type=int, default=100))

    def get_setting(self, key, default=None, **_kwargs):
        return get_nested(self.settings, key, default)

    def set_setting(self, key, value):
        set_nested(self.settings, key, value)
        return True


def runtime_for(tmp_path):
    return AIAgentRuntime(settings_manager=Settings(), history_store=AgentHistoryStore(
        history_path=tmp_path / "application-history.jsonl", mirror_project_history=False))


def session_for(runtime, competence="application"):
    context = AgentContextSnapshot("settings", competence=competence, session_id="app")
    request = AgentChatRequest("turn", "app", "Change a setting", invocation_context={"competence": competence})
    return runtime.create_tool_session(request, context)


def approved(proposal, context):
    return ActionRequest(proposal["kind"], proposal["input_payload"], context=context,
                         request_id=proposal["action_id"], confirmed=True, preview_token=proposal["preview_token"])


def test_registered_window_navigation_preview_apply_and_revocation(qtbot, tmp_path):
    runtime = runtime_for(tmp_path)
    registry = application_surface_registry()
    window = QWidget()
    qtbot.addWidget(window)
    window.setWindowTitle("Settings")
    ref = registry.register("settings", window, runtime.settings_manager)
    assert registry.register("settings", window, runtime.settings_manager) == ref
    session = session_for(runtime)
    surfaces = session.invoke("application.list_surfaces", {}).payload["output"]["surfaces"]
    assert [row["surface_ref"] for row in surfaces] == [ref]
    prepared = session.invoke("application.open_surface", {"surface_ref": ref})
    assert len(prepared.proposed_actions) == 1
    assert not window.isVisible()
    request = approved(prepared.proposed_actions[0], session.context)
    assert runtime.apply_action(request).status is ActionStatus.APPLIED
    assert window.isVisible()
    assert runtime.apply_action(request).status is ActionStatus.BLOCKED
    registry.unregister(ref)
    assert runtime.preview_action(replace(request, preview_token="")).status is ActionStatus.BLOCKED
    session.cancel()


def test_surface_registry_isolates_settings_scope_and_removes_deleted_owner(qtbot):
    registry = application_surface_registry()
    settings, foreign = Settings(), Settings()
    widget = QWidget()
    ref = registry.register("selector", widget, settings)
    assert not registry.surfaces(foreign)
    with pytest.raises(ValueError):
        registry.resolve(ref, foreign)
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not registry.surfaces(settings)
    with pytest.raises(ValueError):
        registry.resolve(ref, settings)


def test_settings_tools_propose_once_and_reject_stale_value(qtbot, tmp_path):
    runtime = runtime_for(tmp_path)
    session = session_for(runtime, "settings_dependencies")
    catalog = {tool["name"] for tool in session.catalog}
    assert {"settings.list_values", "settings.read_value", "settings.patch_values"} <= catalog
    read = session.invoke("settings.read_value", {"key": "ui.scale"})
    revision = read.payload["output"]["revision"]
    proposal = session.invoke("settings.set_non_secret_value", {
        "key": "ui.scale", "value": 125, "expected_revision": revision})
    assert len(proposal.proposed_actions) == 1
    assert runtime.settings_manager.get_setting("ui.scale") == 100
    request = approved(proposal.proposed_actions[0], session.context)
    runtime.settings_manager.set_setting("ui.scale", 110)
    assert runtime.apply_action(request).status is ActionStatus.BLOCKED
    assert runtime.settings_manager.get_setting("ui.scale") == 110
    session.cancel()


@pytest.mark.parametrize("revoke", ["close", "unregister"])
def test_borrowed_window_revokes_preview_and_restores_unattached_adapter(qtbot, tmp_path, revoke):
    runtime = runtime_for(tmp_path)
    original = runtime.action_router.adapters["settings_dependencies"]
    window = QWidget()
    qtbot.addWidget(window)
    registry = application_surface_registry()
    ref = registry.register("settings", window, runtime.settings_manager)
    session = session_for(runtime, "settings_dependencies")
    assert runtime.action_router.adapters["settings_dependencies"].host_main_window is window
    revision = session.invoke("settings.read_value", {"key": "ui.scale"}).payload["output"]["revision"]
    proposal = session.invoke("settings.set_non_secret_value", {
        "key": "ui.scale", "value": 125, "expected_revision": revision}).proposed_actions[0]
    if revoke == "close":
        window._cleanup_started = True
    else:
        registry.unregister(ref)
    result = runtime.apply_action(approved(proposal, session.context))
    assert result.error_code == "agent.application.owner_closed"
    assert runtime.settings_manager.get_setting("ui.scale") == 100
    fresh = session_for(runtime, "settings_dependencies")
    assert runtime.action_router.adapters["settings_dependencies"] is original
    assert "settings_main_window" not in runtime._attachments
    assert session.invoke("settings.read_value", {"key": "ui.scale"}).payload["error_code"] == "agent.tool_owner_changed"
    fresh.cancel()
    session.cancel()


def test_application_previews_are_revoked_when_turn_stops(qtbot, tmp_path):
    runtime = runtime_for(tmp_path)
    widget = QWidget()
    qtbot.addWidget(widget)
    ref = application_surface_registry().register("selector", widget, runtime.settings_manager)
    session = session_for(runtime)
    proposal = session.invoke("application.open_surface", {"surface_ref": ref}).proposed_actions[0]
    session.cancel()
    assert runtime.apply_action(approved(proposal, session.context)).status is ActionStatus.BLOCKED
    assert not widget.isVisible()


def test_the_view_follows_the_person_to_a_window_opened_during_the_turn(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr("screen_selector.selector.application.workspace_view.workspace_view",
                        lambda window: {"window": window and window.windowTitle()})
    runtime = runtime_for(tmp_path)
    session = session_for(runtime)

    def opened(title):
        window = QWidget()
        window.setWindowTitle(title)
        qtbot.addWidget(window)
        application_surface_registry().register("selector", window, runtime.settings_manager)
        return window

    def seen():
        return session.invoke("workspace.view", {}).payload

    assert seen()["output"] == {"window": None}
    first = opened("first")
    assert seen()["output"] == {"window": "first"}
    first._selector_close_accepted = True
    assert seen()["output"] == {"window": None}
    opened("second")
    assert seen()["output"] == {"window": "second"}
    third = opened("third")
    assert seen()["error_code"] == "agent.workspace.selector_ambiguous"
    runtime.attach("selector_main_window", third)
    assert seen()["output"] == {"window": "third"}
    # A delegated chat looks only at the window it was given.
    runtime._application_scope_fixed = True
    third._selector_close_accepted = True
    assert seen()["output"] == {"window": None}
    session.cancel()


def test_settings_pages_use_live_composition_and_preserve_zero_index(qtbot, tmp_path):
    runtime = runtime_for(tmp_path)
    window = QWidget()
    qtbot.addWidget(window)
    window.nav_list = QListWidget(window)
    window._page_specs = [{"attr": "account_page"}, {"attr": "documentation_tab"}]
    window._nav_items = []
    for label, index, section in (("Account", 0, "profile"), ("Support", 0, "support"), ("Docs", 1, "")):
        item = QListWidgetItem(label, window.nav_list)
        item.setData(Qt.ItemDataRole.UserRole, section)
        window._nav_items.append((item, index))
    selected = []
    window._select_page_index = lambda index: selected.append(index)
    window._open_account_nav_section = lambda item: selected.append(item.data(Qt.ItemDataRole.UserRole))
    application_surface_registry().register("settings", window, runtime.settings_manager)
    session = session_for(runtime, "settings_dependencies")
    pages = session.invoke("settings.list_pages", {}).payload["output"]["pages"]
    assert [page["page_id"] for page in pages] == ["account_page", "account_page:support", "documentation_tab"]
    for page, expected in ((0, "profile"), ("account_page:support", "support"), ("documentation_tab", 1)):
        proposal = session.invoke("settings.open_page", {"page": page}).proposed_actions[0]
        assert runtime.apply_action(approved(proposal, session.context)).status is ActionStatus.APPLIED
        assert selected[-1] == expected
    invalid = session.invoke("settings.open_page", {"page": 999})
    assert invalid.payload["status"] == "blocked"
    assert not invalid.proposed_actions
    session.cancel()


def test_application_session_reads_documentation_through_existing_owner(qtbot, tmp_path):
    from gui.docs.data import load_doc_pages
    runtime = runtime_for(tmp_path)
    session = session_for(runtime, "i18n_docs")
    page_id = load_doc_pages()[0].key
    result = session.invoke("docs.search", {"query": page_id})
    assert result.payload["status"] == "applied"
    rows = result.payload["output"]["matches"]
    assert rows
    page = session.invoke("docs.summarize_page", {"doc_id": rows[0]["page_key"]})
    assert page.payload["status"] == "applied"
    assert page.payload["output"]["summary"]
    assert not page.proposed_actions
    session.cancel()


def test_settings_task_delegates_without_selector_project(qtbot, tmp_path, provider):
    from tests.test_ai_agent_task_lifecycle import window_for
    from llm.core.contracts import LLMInvokeResponse, LLMUsage

    runtime = runtime_for(tmp_path)
    runtime.settings_manager.set_setting("ai_agent.action_display_mode", "quiet")
    context = AgentContextSnapshot("settings", competence="settings_dependencies", session_id="application")
    window = window_for(SimpleNamespace(runtime=runtime, context=context), tmp_path, qtbot)
    combo = window.views.task_mode_combo
    combo.setCurrentIndex(combo.findData("delegated"))
    calls = []

    def invoke(call):
        payload = json.loads(call.user_prompt)
        calls.append(payload)
        if len(calls) == 1:
            tool, arguments = "settings.read_value", {"key": "ui.scale"}
        elif len(calls) == 2:
            revision = payload["tool_conversation"][-1]["result"]["output"]["revision"]
            tool, arguments = "settings.set_non_secret_value", {"key": "ui.scale", "value": 125, "expected_revision": revision}
        else:
            assert runtime.settings_manager.get_setting("ui.scale") == 125
            text = json.dumps({"type": "answer", "tool": "", "arguments": "{}", "answer": "Сохранено."})
            return LLMInvokeResponse(text, call.profile_id, call.model_id, usage=LLMUsage(20, 10, 30))
        text = json.dumps({"type": "tool", "tool": tool, "arguments": json.dumps(arguments), "answer": ""})
        return LLMInvokeResponse(text, call.profile_id, call.model_id, usage=LLMUsage(20, 10, 30))

    provider[0].invoke = invoke
    try:
        window.submit_task_text("Измени ui.scale на 125")
        qtbot.waitUntil(lambda: window._task_state.phase in {"completed", "failed", "blocked"}
                        and not window.is_chat_busy(), timeout=15000)
        assert window._task_state.phase == "completed"
        assert len(calls) == 3
        assert runtime.settings_manager.get_setting("ui.scale") == 125
    finally:
        window.close()


def test_service_status_tools_reuse_read_only_owners(qtbot, tmp_path):
    from tests.test_ai_agent_runtime_dependency_aliases import _FakeRuntimeDependencyService
    runtime = runtime_for(tmp_path)
    runtime.settings_manager.set_setting("voice_recognition.recognizer_type", "openai")
    voice = session_for(runtime, "voice")
    result = voice.invoke("voice.explain_state", {})
    assert result.payload["status"] == "applied"
    assert result.payload["output"]["settings"]["summary"]["recognizer_type"] == "openai"
    assert result.payload["output"]["guardrails"] == {
        "starts_recognition": False, "executes_command": False, "reads_secret_values": False}
    assert not result.proposed_actions
    voice.cancel()
    runtime.action_router.adapters["runtime_dependencies"]._service = _FakeRuntimeDependencyService()
    dependencies = session_for(runtime, "runtime_dependencies")
    result = dependencies.invoke("runtime_dependency.explain_status", {"component_id": "ml.runtime"})
    assert result.payload["status"] == "applied"
    assert result.payload["output"]["components"][0]["id"] == "ml.runtime"
    assert not result.proposed_actions
    assert dependencies.invoke("runtime_dependency.repair", {"component_id": "ml.runtime"}).payload["status"] == "blocked"
    dependencies.cancel()


def test_timeline_local_store_uses_the_same_proposal_path_and_rejects_mixed_patch(qtbot, tmp_path, monkeypatch):
    from dataclasses import fields
    from screen_selector.cv.timeline import settings as timeline
    path = tmp_path / "timeline.json"
    monkeypatch.setattr(timeline, "timeline_settings_path", lambda: path)
    runtime = runtime_for(tmp_path)
    session = session_for(runtime, "settings_dependencies")
    key = "timeline_module.implementation"
    catalog = session.invoke("settings.list_values", {"owner": "timeline_module", "limit": 100})
    settings = catalog.payload["output"]["settings"]
    expected_keys = {"timeline_module." + field.name for field in fields(timeline.TimelineModuleSettings)}
    assert {setting["key"] for setting in settings} == expected_keys
    assert len(settings) == len(expected_keys)
    read = session.invoke("settings.read_value", {"key": key}).payload["output"]
    proposal = session.invoke("settings.set_non_secret_value", {
        "key": key, "value": "legacy", "expected_revision": read["revision"]}).proposed_actions[0]
    assert not path.exists()
    result = runtime.apply_action(approved(proposal, session.context))
    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["store"] == "timeline_module"
    assert timeline.load_timeline_settings_strict().implementation == "legacy"
    assert "timeline_module" not in runtime.settings_manager.settings
    current = session.invoke("settings.read_value", {"key": key}).payload["output"]
    scale = session.invoke("settings.read_value", {"key": "ui.scale"}).payload["output"]
    original = path.read_bytes()
    mixed = session.invoke("settings.patch_values", {"patch": {key: "advanced", "ui.scale": 125},
        "expected_revisions": {key: current["revision"], "ui.scale": scale["revision"]}})
    assert mixed.payload["error_code"] == "agent.settings.patch_multiple_stores"
    assert path.read_bytes() == original and runtime.settings_manager.get_setting("ui.scale") == 100
    session.cancel()
