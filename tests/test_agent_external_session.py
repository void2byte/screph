"""Real external HTTP -> Qt dispatcher -> Selector preview/apply/continuation."""

from dataclasses import replace
import json
from threading import Event, Thread
from types import SimpleNamespace

import pytest

from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.external.client import ScrephClient
from ai_agent.external.session import ExternalAgentSession
from ai_agent.ui.workspace import AgentWorkspaceWindow
from tests.test_ai_agent_element_commands import commands


@pytest.fixture(autouse=True)
def isolated_external_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    import platform
    from ai_agent import history
    from llm.core.connections import LLMConnectionService
    from runtime.agent_hosts.codex.account_profile import AccountProfile
    from runtime.agent_skills import SkillLibrary
    from runtime.agent_hosts.codex import desktop
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    monkeypatch.setattr(history, "default_history_path", lambda: tmp_path / "agent-history.jsonl")
    monkeypatch.setattr(LLMConnectionService, "list_available_models", lambda *_, **__: [])
    monkeypatch.setattr(SkillLibrary, "_profile", lambda self: AccountProfile(tmp_path / "skill-home"))
    monkeypatch.setattr(SkillLibrary, "_catalog", lambda *args, **kwargs: ([], [], [], "codex"))
    monkeypatch.setattr(desktop, "open_workspace", lambda *_, **__: None)
    from ai_agent.external import change_queue
    # A loaded machine must not turn a served call into a refused one.
    monkeypatch.setattr(change_queue, "START_SECONDS", 20.0)


def remote(qtbot, callback):
    done, result = Event(), []
    def run():
        try:
            result.append(callback())
        except BaseException as exc:
            result.append(exc)
        finally:
            done.set()
    thread = Thread(target=run, daemon=True)
    thread.start()
    qtbot.waitUntil(done.is_set, timeout=120000)
    thread.join(1)
    if isinstance(result[0], BaseException):
        raise result[0]
    return result[0]


def payload(result):
    assert not result.get("isError"), result
    return json.loads(result["content"][0]["text"])


def drain(qtbot, session):
    session.cancel()
    qtbot.waitUntil(lambda: not session._cleanup_thread.is_alive(), timeout=20000)


@pytest.mark.parametrize("mode,permission", [
    ("manual", "confirm"), ("manual", "full_access"),
    ("delegated", "confirm"), ("delegated", "full_access"),
])
def test_external_canvas_review_resume_receipt_and_stop(commands, tmp_path, qtbot, monkeypatch, mode, permission):
    from ai_agent.external import handoff
    prepare = handoff.create_handoff_bundle
    launch_errors = []
    def prepare_with_diagnostics(*args, **kwargs):
        try:
            return prepare(*args, **kwargs)
        except Exception as exc:
            launch_errors.append((type(exc).__name__, str(exc)))
            raise
    monkeypatch.setattr(handoff, "create_handoff_bundle", prepare_with_diagnostics)
    commands.settings.set_setting("ai_agent.agent.default_backend", "custom")
    commands.settings.set_setting("codex_agent.permission_mode", permission)
    window = AgentWorkspaceWindow(runtime=commands.runtime, context=commands.context,
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(path=tmp_path / "ui.json"))
    qtbot.addWidget(window)
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData(mode))
    window.views.task_edit.setPlainText(commands.request.text)
    window.views.codex_desktop_btn.click()
    session = window._chat_execution.external
    assert session is not None
    try:
        qtbot.waitUntil(lambda: session.closed.is_set() or
                       (session.bundle is not None and session.server._server.started), timeout=30000)
        assert session.bundle is not None and not session.closed.is_set(), launch_errors
        client = ScrephClient(session.bundle.connection_path)
        catalog = payload(remote(qtbot, client.catalog))["tools"]
        assert "canvas.query_elements" in {tool["name"] for tool in catalog}
        context = payload(remote(qtbot, client.context))
        assert context["task"] == commands.request.text
        from ai_agent.chat.application_guidance import APPLICATION_WORK_GUIDANCE, EXTERNAL_TASK_GUIDANCE
        assert context["application_instructions"] == EXTERNAL_TASK_GUIDANCE
        assert "screph_app_" not in context["application_instructions"]
        from ai_agent.external.server_instructions import TASK_MCP_INSTRUCTIONS
        assert remote(qtbot, lambda: client.exchange({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"},
        }}))["result"]["instructions"] == TASK_MCP_INSTRUCTIONS
        assert APPLICATION_WORK_GUIDANCE in context["application_instructions"]
        assert "selected_skill_instructions" in context
        monkeypatch.setattr(session.service.skills, "selected_text", lambda: "Explicitly selected skill body")
        assert payload(remote(qtbot, client.context))["selected_skill_instructions"] == "Explicitly selected skill body"
        queried = payload(remote(qtbot, lambda: client.call("canvas.query_elements", {
            "conditions": [{"metric": "diagonal", "operator": "lt", "value": 10}]})))
        query = queried["output"]
        assert query["total_count"] == 1
        if mode == "delegated" and permission == "full_access":
            rename = payload(remote(qtbot, lambda: client.call("canvas.rename_elements", {
                "query_ref": query["query_ref"], "mode": "replace", "text": "External renamed"})))
            assert rename["status"] == "preview"
            qtbot.waitUntil(lambda: session.waiting and window._task_state.phase == "running"
                and bool(window._task_state.snapshot().get("decisions")), timeout=10000)
            assert payload(remote(qtbot, client.status))["task"]["decisions"][-1]["status"] == "applied"
            query = payload(remote(qtbot, lambda: client.call("canvas.query_elements", {
                "conditions": [{"metric": "diagonal", "operator": "lt", "value": 10}]})))["output"]
            assert query["elements"][0]["name"] == "External renamed"
        prepared = payload(remote(qtbot, lambda: client.call("canvas.delete_elements", {"query_ref": query["query_ref"]})))
        assert prepared["status"] == "preview"
        automatic = mode == "delegated" and permission == "full_access"
        if not automatic:
            qtbot.waitUntil(lambda: window._task_state.phase == "awaiting_confirmation")
            assert "2" in commands.canvas.elements_cache
            blocked = payload(remote(qtbot, lambda: client.call("canvas.query_elements", {})))
            assert blocked["status"] == "awaiting_review"
            records = window.store.load_actions()
            proposal = next(record for record in records if record.get("metadata", {}).get("phase") == "proposed_action"
                            and record.get("action_kind") == "canvas.delete_elements")
            window._approve_action_record(proposal)
        try:
            qtbot.waitUntil(lambda: "2" not in commands.canvas.elements_cache, timeout=10000)
        except Exception as exc:
            raise AssertionError({"phase": window._task_state.phase,
                "status": window.views.status_label.text(),
                "actions": window.store.load_actions()}) from exc
        qtbot.waitUntil(lambda: session.waiting and window._task_state.phase == "running", timeout=10000)
        state = payload(remote(qtbot, client.status))
        assert state["ready"] is True
        assert state["task"]["decisions"][-1]["status"] == "applied"
        followup = payload(remote(qtbot, client.context))
        assert followup["task_memory"]["decisions"][-1]["status"] == "applied"
        assert payload(remote(qtbot, lambda: client.call("canvas.query_elements", {})))["output"]["total_count"] == 3
        assert commands.history.stack.count() == (2 if automatic else 1)
        if automatic:
            delegated = window._delegated_execution
            assert not delegated.grant.revoked_reason
            assert any(row["kind"] == "canvas.delete_elements" and row["status"] == "applied"
                       for row in delegated.grant.receipts.values())

            def apply_external(kind, arguments):
                before = len(delegated.grant.receipts)
                prepared = payload(remote(qtbot, lambda: client.call(kind, arguments)))
                assert prepared["status"] == "preview", prepared
                qtbot.waitUntil(lambda: session.waiting and window._task_state.phase == "running"
                    and len(delegated.grant.receipts) == before + 1, timeout=10000)
                assert list(delegated.grant.receipts.values())[-1]["status"] == "applied"

            for direction in ("undo", "redo", "undo"):
                history = payload(remote(qtbot, lambda: client.call("canvas.inspect_history", {})))["output"]
                apply_external(f"canvas.{direction}", {"history_ref": history["history_ref"],
                    "expected_revision": history["revision"], "entry_id": history[f"{direction}_entry_id"]})
                assert ("2" in commands.canvas.elements_cache) == (direction == "undo")
            for locked in (True, False):
                fresh = payload(remote(qtbot, lambda: client.call("canvas.query_elements", {"element_ids": ["2"]})))["output"]
                apply_external("canvas.set_elements_locked", {"query_ref": fresh["query_ref"], "locked": locked})
                assert commands.service.query({"element_ids": ["2"]})["elements"][0]["locked"] is locked
        else:
            assert commands.history.undo().ok
        assert "2" in commands.canvas.elements_cache
        # Owner edits invalidate the old query instead of redirecting a mutation.
        stale = payload(remote(qtbot, lambda: client.call("canvas.delete_elements", {"query_ref": query["query_ref"]})))
        assert stale["status"] == "blocked"
        connection = session.bundle.connection_path
        window.stop_task()
        assert session.closed.is_set()
        qtbot.waitUntil(lambda: not session._cleanup_thread.is_alive(), timeout=20000)
        assert not connection.exists()
    finally:
        if not session.closed.is_set():
            window.stop_task()
            drain(qtbot, session)
        window.close()


def test_person_rejection_closes_the_task_for_the_agent(commands, tmp_path, qtbot):
    commands.settings.set_setting("ai_agent.agent.default_backend", "custom")
    window = AgentWorkspaceWindow(runtime=commands.runtime, context=commands.context,
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(path=tmp_path / "ui.json"))
    qtbot.addWidget(window)
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData("manual"))
    window.views.task_edit.setPlainText("Delete the short element")
    window.views.codex_desktop_btn.click()
    session = window._chat_execution.external
    try:
        qtbot.waitUntil(lambda: session.bundle is not None and session.server._server.started, timeout=60000)
        client = ScrephClient(session.bundle.connection_path)
        query = payload(remote(qtbot, lambda: client.call("canvas.query_elements", {})))["output"]
        assert payload(remote(qtbot, lambda: client.call(
            "canvas.delete_elements", {"query_ref": query["query_ref"]})))["status"] == "preview"
        qtbot.waitUntil(lambda: window._task_state.phase == "awaiting_confirmation", timeout=20000)
        assert payload(remote(qtbot, client.context))["status"] == "awaiting_review"
        window._reject_action_record(next(record for record in window.store.load_actions()
            if record.get("metadata", {}).get("phase") == "proposed_action"))
        for again in (lambda: client.call("canvas.query_elements", {}), client.context, client.catalog):
            refused = payload(remote(qtbot, again))
            assert (refused["status"], refused["error_code"]) == ("rejected", "agent.action_rejected")
            assert "The person rejected" in refused["message"] and "Do not repeat" in refused["next"]
        status = payload(remote(qtbot, client.status))
        assert status["task"]["phase"] == "cancelled" and not status["ready"]
        assert status["message"] == refused["message"] and status["next"] == refused["next"]
        assert "2" in commands.canvas.elements_cache
    finally:
        window.stop_task()
        drain(qtbot, session)
        window.close()


def test_external_context_delivers_approved_file_image_and_detects_change(commands, tmp_path, qtbot):
    from PIL import Image
    image = tmp_path / "source.png"
    Image.new("RGB", (10, 12), "red").save(image)
    request = replace(commands.request, attachment_context={"mode": "text_with_images", "allow_images": True,
        "require_artifact_consent": True, "artifact_consent_granted": True,
        "image_refs": [{"id": "file-image", "path": str(image)}]})
    session = ExternalAgentSession(commands.runtime, status_provider=lambda: {"phase": "running"})
    session.begin_turn(request, commands.context)
    session.open(tmp_path / "external")
    try:
        qtbot.waitUntil(lambda: session.bundle is not None, timeout=30000)
        client = ScrephClient(session.bundle.connection_path)
        delivered = remote(qtbot, client.context)
        assert delivered["content"][1]["type"] == "image"
        assert payload(delivered)["delivered_images"]["items"][0]["id"] == "file-image"
        Image.new("RGB", (10, 12), "blue").save(image)
        refused = remote(qtbot, client.context)
        assert refused["isError"] is True
        # The reason is named, not hidden behind the transport's generic failure.
        reason = json.loads(refused["content"][0]["text"])
        assert (reason["status"], reason["error_code"]) == ("blocked", "agent.image_changed")
    finally:
        drain(qtbot, session)


def test_stop_before_bundle_activation_never_opens_desktop(commands, tmp_path, qtbot, monkeypatch):
    from runtime.agent_hosts.codex import desktop
    calls = []
    monkeypatch.setattr(desktop, "open_workspace", lambda *a, **kw: calls.append(a))
    session = ExternalAgentSession(commands.runtime, status_provider=lambda: {})
    session.begin_turn(commands.request, commands.context)
    generation = session._generation
    session.cancel()
    session._activate_desktop(generation)
    assert calls == []
    qtbot.waitUntil(lambda: not session._cleanup_thread.is_alive(), timeout=20000)


def test_owner_cancel_failure_still_revokes_and_drains_external_resources(commands, qtbot, monkeypatch):
    session = ExternalAgentSession(commands.runtime, status_provider=lambda: {})
    session.begin_turn(commands.request, commands.context)
    removed, stopped = Event(), Event()
    session.bundle = SimpleNamespace(remove_connection=removed.set)
    session.server = SimpleNamespace(__exit__=stopped.set)

    def failed_owner_cancel():
        raise RuntimeError("owner cancellation failed")

    monkeypatch.setattr(session.dispatcher, "cancel", failed_owner_cancel)
    session.cancel()
    assert session.closed.is_set()
    assert not session.waiting
    qtbot.waitUntil(lambda: not session._cleanup_thread.is_alive(), timeout=20000)
    assert removed.is_set() and stopped.is_set()
    assert session.call("screph_catalog", {})["error_code"] == "agent.control.task_inactive"
