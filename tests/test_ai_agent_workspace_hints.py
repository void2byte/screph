from __future__ import annotations

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from ai_agent import AIAgentRuntime, AgentHintCandidate
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.contracts import AgentContextSnapshot
from ai_agent.settings_tab import AIAgentSettingsTab
from ai_agent.ui.workspace import AgentWorkspaceWindow

_APP = QApplication.instance() or QApplication([])


def _wait_until(predicate, *, timeout_ms=5000, interval_ms=10):
    deadline = time.monotonic() + timeout_ms / 1000.0
    while time.monotonic() < deadline:
        _APP.processEvents()
        if predicate():
            return True
        _APP.processEvents()
        time.sleep(interval_ms / 1000.0)
    _APP.processEvents()
    return bool(predicate())


class _FakeSettingsManager:
    def __init__(self, values=None):
        self.values = {
            "ai_agent.enabled": True,
            "ai_agent.activation_mode": "proactive",
            **dict(values or {}),
        }

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        self.values[key] = value
        return True

    def update_settings(self, values):
        self.values.update(values)
        return True


def test_workspace_renders_pending_hint_and_accepts_as_action_record(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.publish_event(
        kind="agent.dependencies.component_broken",
        source="runtime_dependencies",
        payload={"component_id": "opencv"},
        event_id="evt_workspace_hint",
    )
    hints = runtime.pending_hints()
    assert len(hints) == 1
    candidate = hints[0]
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="workspace_hint_session",
    )
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=AgentContextSnapshot(
            source="settings",
            competence="runtime_dependency",
        ),
        store=store,
    )

    assert window.views.hints_list.card_count() == 1
    window._accept_hint(candidate)

    assert runtime.pending_hints() == ()
    assert window.views.hints_list.card_count() == 0
    messages = store.load_messages(limit=10)
    actions = store.load_actions(limit=10)
    timeline = store.load_timeline(limit=10)
    assert messages[-1]["metadata"]["code"] == "agent.hint_consumed"
    assert messages[-1]["metadata"]["hint_id"] == "hint:evt_workspace_hint"
    assert messages[-1]["metadata"]["category"] == "runtime_dependency"
    assert messages[-1]["metadata"]["priority"] == 85
    assert messages[-1]["metadata"]["occurrence_count"] == 1
    assert actions[-1]["action_kind"] == "runtime_dependency.explain_status"
    assert actions[-1]["metadata"]["phase"] == "proposed_action"
    assert actions[-1]["metadata"]["action_request"]["input_payload"] == {
        "component_id": "opencv"
    }
    assert any(row["kind"] == "agent_hint_consumed" for row in timeline)
    assert any(row["kind"] == "action_proposed" for row in timeline)
    consumed_row = next(
        row for row in timeline if row["kind"] == "agent_hint_consumed"
    )
    assert consumed_row["metadata"]["hint_digest_before"]["total"] == 1
    assert consumed_row["metadata"]["hint_digest_after"]["total"] == 0


def test_workspace_can_open_pending_hint_as_chat_task_without_action_record(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.publish_event(
        kind="agent.docs.search_requested",
        source="docs",
        payload={"query": "voice settings"},
        event_id="evt_hint_chat",
    )
    hints = runtime.pending_hints()
    assert len(hints) == 1
    candidate = hints[0]
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="workspace_hint_chat_session",
    )
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=AgentContextSnapshot(source="workspace"),
        store=store,
    )

    window._open_hint_in_chat(candidate)

    assert runtime.pending_hints() == ()
    assert window.views.hints_list.card_count() == 0
    assert "agent.docs.search_requested" in window.views.task_edit.toPlainText()
    assert "docs.search" in window.views.task_edit.toPlainText()
    assert store.load_actions(limit=10) == []
    timeline = store.load_timeline(limit=10)
    assert timeline[-1]["kind"] == "agent_hint_opened_in_chat"
    assert timeline[-1]["metadata"]["hint_id"] == "hint:evt_hint_chat"
    assert timeline[-1]["metadata"]["category"] == "docs"
    assert timeline[-1]["metadata"]["occurrence_count"] == 1
    assert timeline[-1]["metadata"]["hint_digest_before"]["total"] == 1
    assert timeline[-1]["metadata"]["hint_digest_after"]["total"] == 0


def test_workspace_hint_refresh_loads_events_published_after_open(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="workspace_hint_refresh_session",
    )
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=AgentContextSnapshot(source="workspace"),
        store=store,
    )

    assert window.views.hints_list.card_count() == 0
    assert "0" in window.views.hints_count_label.text()

    runtime.publish_event(
        kind="agent.updates.check_finished",
        source="updates",
        payload={"status": "failed"},
        event_id="evt_after_open",
    )
    assert runtime.pending_hints()
    assert window.views.hints_list.card_count() == 0

    window.views.hints_refresh_btn.click()

    assert window.views.hints_list.card_count() == 1
    assert "1" in window.views.hints_count_label.text()
    hint = window.views.hints_list.card_at(0).hint()
    assert hint is not None
    assert hint.event_id == "evt_after_open"


def test_workspace_hint_inbox_filters_without_mutating_runtime_queue(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.publish_event(
        kind="agent.account.auth_error",
        source="account",
        payload={"status": "token_invalid"},
        event_id="evt_filter_account",
    )
    runtime.publish_event(
        kind="agent.updates.check_finished",
        source="updates",
        payload={"status": "failed"},
        event_id="evt_filter_updates",
    )
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="workspace_hint_filter_session",
    )
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=AgentContextSnapshot(source="workspace"),
        store=store,
    )

    assert len(runtime.pending_hints()) == 2
    assert window.views.hints_list.card_count() == 2

    window.views.hints_filter_edit.setText("updates")

    assert len(runtime.pending_hints()) == 2
    assert window.views.hints_list.card_count() == 1
    assert "1/2" in window.views.hints_count_label.text()
    visible_hint = window.views.hints_list.card_at(0).hint()
    assert visible_hint is not None
    assert visible_hint.source == "updates"

    window.views.hints_filter_clear_btn.click()

    assert window.views.hints_list.card_count() == 2
    assert "2" in window.views.hints_count_label.text()


def test_workspace_hint_inbox_sorts_by_priority_and_filters_category(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.publish_event(
        kind="agent.docs.search_requested",
        source="docs",
        payload={"query": "voice"},
        event_id="evt_priority_docs",
    )
    runtime.publish_event(
        kind="agent.crash.report_available",
        source="crash",
        payload={"report_id": "last"},
        event_id="evt_priority_crash",
    )
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="workspace_hint_priority_session",
    )
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=AgentContextSnapshot(source="workspace"),
        store=store,
    )

    assert window.views.hints_list.card_count() == 2
    first = window.views.hints_list.card_at(0).hint()
    second = window.views.hints_list.card_at(1).hint()
    assert first is not None
    assert second is not None
    assert first.category == "crash"
    assert first.priority > second.priority

    window.views.hints_filter_edit.setText("docs")

    assert window.views.hints_list.card_count() == 1
    visible = window.views.hints_list.card_at(0).hint()
    assert visible is not None
    assert visible.category == "docs"


def test_workspace_hint_card_shows_coalesced_occurrence_count(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.publish_event(
        kind="agent.updates.check_finished",
        source="updates",
        payload={"status": "failed"},
        event_id="evt_card_group_1",
    )
    runtime.publish_event(
        kind="agent.updates.check_finished",
        source="updates",
        payload={"status": "failed"},
        event_id="evt_card_group_2",
    )
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="workspace_hint_group_session",
    )
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=AgentContextSnapshot(source="workspace"),
        store=store,
    )

    assert window.views.hints_list.card_count() == 1
    card = window.views.hints_list.card_at(0)
    assert card.hint() is not None
    assert card.hint().occurrence_count == 2
    # An earlier window of the same process may have installed the Russian catalog.
    assert card.meta_label.text() == card.tr(
        "Event: {kind} | source={source} | category={category} | priority={priority} | count={count}"
    ).format(kind="agent.updates.check_finished", source="updates", category="updates",
             priority=card.hint().priority, count=2)
    assert "2" in card.answer_label.text()
    assert "updates=1" in window.views.hints_digest_label.text()
    assert "повторов=1" in window.views.hints_digest_label.text()


def test_workspace_hint_history_metadata_preserves_coalesced_group(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.publish_event(
        kind="agent.updates.check_finished",
        source="updates",
        payload={"status": "failed"},
        event_id="evt_history_group_1",
    )
    runtime.publish_event(
        kind="agent.updates.check_finished",
        source="updates",
        payload={"status": "failed"},
        event_id="evt_history_group_2",
    )
    hint = runtime.pending_hints()[0]
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="workspace_hint_history_group_session",
    )
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=AgentContextSnapshot(source="workspace"),
        store=store,
    )

    window._open_hint_in_chat(hint)

    timeline = store.load_timeline(limit=10)
    metadata = timeline[-1]["metadata"]
    assert timeline[-1]["kind"] == "agent_hint_opened_in_chat"
    assert metadata["occurrence_count"] == 2
    assert metadata["last_event_id"] == "evt_history_group_2"
    assert metadata["group_key"]
    assert metadata["category"] == "updates"


def test_workspace_auto_refreshes_when_runtime_hint_queue_changes(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="workspace_hint_auto_refresh_session",
    )
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=AgentContextSnapshot(source="workspace"),
        store=store,
    )

    runtime.publish_event(
        kind="agent.account.auth_error",
        source="account",
        payload={"status": "token_invalid"},
        event_id="evt_auto_refresh",
    )

    assert _wait_until(lambda: window.views.hints_list.card_count() == 1)
    assert "1" in window.views.hints_count_label.text()

    runtime.clear_hints()

    assert _wait_until(lambda: window.views.hints_list.card_count() == 0)
    assert "0" in window.views.hints_count_label.text()


def test_workspace_can_clear_all_pending_hints_from_inbox(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.publish_event(
        kind="agent.account.auth_error",
        source="account",
        payload={"status": "token_invalid"},
        event_id="evt_clear_1",
    )
    runtime.publish_event(
        kind="agent.updates.check_finished",
        source="updates",
        payload={"status": "failed"},
        event_id="evt_clear_2",
    )
    assert len(runtime.pending_hints()) == 2
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="workspace_hint_clear_session",
    )
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=AgentContextSnapshot(source="workspace"),
        store=store,
    )
    assert window.views.hints_list.card_count() == 2

    window.views.hints_clear_btn.click()

    assert runtime.pending_hints() == ()
    assert _wait_until(lambda: window.views.hints_list.card_count() == 0)
    assert "0" in window.views.hints_count_label.text()
    timeline = store.load_timeline(limit=10)
    assert timeline[-1]["kind"] == "agent_hints_cleared"
    assert timeline[-1]["metadata"]["cleared_count"] == 2
    assert timeline[-1]["metadata"]["hint_digest_before"]["total"] == 2
    assert timeline[-1]["metadata"]["hint_digest_before"]["categories"] == {
        "account": 1,
        "updates": 1,
    }
    assert timeline[-1]["metadata"]["hint_digest_after"]["total"] == 0


def test_workspace_prunes_stale_hints_with_timeline_audit(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.publish_event(
        kind="agent.crash.report_available",
        source="crash_reporter",
        payload={"report_id": "last"},
        event_id="evt_workspace_stale",
    )
    fresh = runtime.pending_hints()[0]
    stale = AgentHintCandidate(
        hint_id=fresh.hint_id,
        event_id=fresh.event_id,
        event_kind=fresh.event_kind,
        source=fresh.source,
        response=fresh.response,
        created_at="2026-06-16T10:00:00Z",
        status=fresh.status,
    )
    runtime._hint_queue.clear()
    runtime._hint_queue.append(stale)
    runtime._queued_hint_ids = {stale.hint_id}
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="workspace_hint_prune_session",
    )
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=AgentContextSnapshot(source="workspace"),
        store=store,
    )

    assert runtime.pending_hints() == ()
    assert window.views.hints_list.card_count() == 0
    timeline = store.load_timeline(limit=10)
    assert any(row["kind"] == "agent_hints_pruned" for row in timeline)
    pruned = next(row for row in timeline if row["kind"] == "agent_hints_pruned")
    assert pruned["metadata"]["pruned_count"] == 1
    assert pruned["metadata"]["hint_ids"] == ["hint:evt_workspace_stale"]
    assert pruned["metadata"]["hints"][0]["category"] == "crash"
    assert pruned["metadata"]["hints"][0]["occurrence_count"] == 1
    assert pruned["metadata"]["pruned_hint_digest"]["total"] == 1
    assert pruned["metadata"]["hint_digest_after"]["total"] == 0


def test_workspace_settings_view_uses_assistant_settings_tab(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())

    def _broken_listener():
        raise RuntimeError("listener exploded")

    runtime.add_hint_queue_listener(_broken_listener)
    runtime.publish_event(
        kind="agent.crash.report_available",
        source="crash_reporter",
        payload={"report_id": "last"},
        event_id="evt_settings_hint_error",
    )
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="workspace_hint_settings_session",
    )
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=AgentContextSnapshot(source="workspace"),
        store=store,
    )
    window._refresh_settings_view()

    assert isinstance(window.views.settings_view, AIAgentSettingsTab)

    errors = runtime.recent_hint_queue_errors(limit=20)
    assert len(runtime.pending_hints()) == 1
    assert errors[0]["code"] == ("agent.runtime.hint_queue_listener_failed")
    assert "listener exploded" in errors[0]["message"]


def test_workspace_can_dismiss_pending_hint_without_action_record(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.publish_event(
        kind="agent.crash.report_available",
        source="crash_reporter",
        payload={"report_id": "last"},
        event_id="evt_workspace_dismiss",
    )
    hints = runtime.pending_hints()
    assert len(hints) == 1
    candidate = hints[0]
    store = AgentWorkspaceStore(
        sessions_root=tmp_path / "sessions",
        session_id="workspace_hint_dismiss_session",
    )
    window = AgentWorkspaceWindow(
        runtime=runtime,
        context=AgentContextSnapshot(source="workspace"),
        store=store,
    )

    window._dismiss_hint(candidate)

    assert runtime.pending_hints() == ()
    assert window.views.hints_list.card_count() == 0
    assert store.load_actions(limit=10) == []
    timeline = store.load_timeline(limit=10)
    assert timeline[-1]["kind"] == "agent_hint_dismissed"
    assert timeline[-1]["metadata"]["hint_id"] == "hint:evt_workspace_dismiss"
    assert timeline[-1]["metadata"]["category"] == "crash"
    assert timeline[-1]["metadata"]["occurrence_count"] == 1
    assert timeline[-1]["metadata"]["hint_digest_before"]["total"] == 1
    assert timeline[-1]["metadata"]["hint_digest_after"]["total"] == 0


def test_hint_waits_in_the_list_while_a_task_is_unfinished(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.publish_event(kind="agent.docs.search_requested", source="docs", payload={"query": "voice"})
    window = AgentWorkspaceWindow(
        runtime=runtime, context=AgentContextSnapshot(source="workspace"),
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", session_id="hint_during_task"))
    window._task_state.phase = "awaiting_confirmation"
    window._pending_preview_tokens["proposal"] = ("token", "adapter")
    context = window.context

    window._open_hint_in_chat(runtime.pending_hints()[0])

    assert runtime.pending_hints() and window._pending_preview_tokens and window.context is context
    assert "предмет разговора не изменён" in window.views.status_label.text()
