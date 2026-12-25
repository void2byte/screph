from __future__ import annotations

import os
import time
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from ai_agent import AIAgentRuntime, AgentHintCandidate
from ai_agent.contracts import AgentContextSnapshot
# provided by selector_integration
from ai_agent.ui.selector_integration import (
    install_selector_proactive_hint_popup,
    install_selector_agent_shortcut,
)
from ai_agent.ui import proactive_popup as proactive_popup_ui
from ai_agent.ui import settings_integration as settings_agent_ui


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


from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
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


class _FakeSignal:
    def __init__(self):
        self.handlers = []

    def connect(self, handler):
        self.handlers.append(handler)

    def disconnect(self, handler):
        self.handlers.remove(handler)

    def emit(self, *args, **kwargs):
        for handler in tuple(self.handlers):
            handler(*args, **kwargs)


def test_agent_event_normalizer_builds_stable_event_payload():
    from ai_agent import agent_event_to_payload, normalize_event

    event = normalize_event(
        "agent.canvas.element_selected",
        "selector_canvas",
        {"element_id": "node_1"},
        subject="element:node_1",
        project_ref="C:/project/demo.screph",
        ui_ref="canvas",
        metadata={"signal_name": "selected"},
        event_id="evt_1",
        timestamp="2026-06-18T10:00:00Z",
    )
    payload = agent_event_to_payload(event)

    assert event.event_id == "evt_1"
    assert event.kind == "agent.canvas.element_selected"
    assert payload["payload"]["element_id"] == "node_1"
    assert payload["metadata"]["signal_name"] == "selected"


def test_agent_signal_bridge_publishes_signal_events():
    from ai_agent import AgentSignalBridge

    source = SimpleNamespace(selected=_FakeSignal())
    events = []
    bridge = AgentSignalBridge(max_events=5)
    bridge.attach_source("selector_canvas", source)
    bridge.add_event_sink(events.append)
    binding = bridge.bind_signal(
        source_name="selector_canvas",
        signal_name="selected",
        event_kind="agent.canvas.element_selected",
        payload_builder=lambda element_id: {"element_id": element_id},
        subject="element:node_1",
        ui_ref="canvas",
    )

    source.selected.emit("node_1")

    assert binding.binding_id == (
        "selector_canvas:selected:agent.canvas.element_selected"
    )
    assert len(events) == 1
    assert events[0].payload["element_id"] == "node_1"
    assert events[0].metadata["signal_name"] == "selected"
    assert bridge.events(limit=1)[0] == events[0]
    bridge.disconnect_all()
    assert source.selected.handlers == []


def test_agent_signal_bridge_records_handler_and_sink_errors():
    from ai_agent import AgentSignalBridge

    source = SimpleNamespace(changed=_FakeSignal())
    bridge = AgentSignalBridge()
    bridge.attach_source("cv", source)
    bridge.add_event_sink(lambda _event: (_ for _ in ()).throw(RuntimeError("sink")))
    bridge.bind_signal(
        source_name="cv",
        signal_name="changed",
        event_kind="agent.cv.state_changed",
        payload_builder=lambda *_args: {"ok": True},
    )
    bridge.bind_signal(
        source_name="cv",
        signal_name="changed",
        event_kind="agent.cv.broken",
        payload_builder=lambda *_args: "not-a-mapping",
    )

    source.changed.emit("value")

    codes = [error["code"] for error in bridge.errors()]
    assert "agent.signal_sink_failed" in codes
    assert "agent.signal_handler_failed" in codes
    assert bridge.events(limit=1)[0].kind == "agent.cv.state_changed"


def test_build_context_snapshot_from_agent_event():
    from ai_agent import build_context_snapshot_from_event, normalize_event

    event = normalize_event(
        "agent.capture.frame_selected",
        "capture",
        {"frame_index": 12},
        subject="frame:12",
        project_ref="C:/project/demo.screph",
        ui_ref="timeline",
        event_id="evt_2",
        timestamp="2026-06-18T11:00:00Z",
    )

    snapshot = build_context_snapshot_from_event(event, session_id="session_1")

    assert snapshot.source == "capture"
    assert snapshot.competence == "capture"
    assert snapshot.subject_type == "frame"
    assert snapshot.subject_id == "12"
    assert snapshot.project_path == "C:/project/demo.screph"
    assert snapshot.session_id == "session_1"
    assert snapshot.metadata["agent_event"]["payload"]["frame_index"] == 12


def test_runtime_exposes_passive_signal_bridge_api():
    source = SimpleNamespace(mode_changed=_FakeSignal())
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach_signal_source("selector_canvas", source)
    runtime.bind_signal(
        source_name="selector_canvas",
        signal_name="mode_changed",
        event_kind="agent.canvas.mode_changed",
        payload_builder=lambda mode: {"mode": mode},
    )

    source.mode_changed.emit("select")
    event = runtime.publish_event(
        kind="agent.voice.semantic_command",
        source="voice",
        payload={"text": "раздели область"},
    )

    assert [item.kind for item in runtime.recent_events()] == [
        "agent.canvas.mode_changed",
        "agent.voice.semantic_command",
    ]
    assert event.payload["text"] == "раздели область"
    assert runtime.recent_event_errors() == ()


def test_runtime_rejects_passive_events_when_agent_is_disabled():
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {"ai_agent.enabled": False}
        )
    )

    runtime.publish_event(
        kind="agent.cv.run_finished",
        source="cv",
        payload={"ok": True},
    )

    assert runtime.recent_events() == ()
    assert runtime.pending_hints() == ()


def test_runtime_hint_engine_suppresses_when_button_only():
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {"ai_agent.activation_mode": "button_only"}
        )
    )
    event = runtime.publish_event(
        kind="agent.account.auth_error",
        source="account",
        payload={"status": "token_invalid"},
        event_id="evt_auth",
    )

    response = runtime.build_hint_for_event(event)

    assert response.answer == ""
    assert response.proposed_actions == ()
    assert response.diagnostics["code"] == "agent.hint_suppressed"
    assert response.diagnostics["reason"] == "proactive_disabled"


def test_runtime_hint_engine_builds_allowlisted_proposed_action():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    event = runtime.publish_event(
        kind="agent.dependencies.component_broken",
        source="runtime_dependencies",
        payload={"component_id": "ml.runtime"},
        event_id="evt_dep",
    )

    response = runtime.build_hint_for_event(event)

    assert response.diagnostics["code"] == "agent.hint_ready"
    assert response.diagnostics["category"] == "runtime_dependency"
    assert response.diagnostics["priority"] == 85
    assert "Runtime component" in response.answer
    assert len(response.proposed_actions) == 1
    action = response.proposed_actions[0]
    assert action.action_id == "hint:evt_dep:runtime_dependency.explain_status"
    assert action.kind == "runtime_dependency.explain_status"
    assert action.input_payload == {"component_id": "ml.runtime"}
    assert action.permission_required is False


def test_runtime_hint_engine_reports_no_rule_for_unknown_event():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    event = runtime.publish_event(
        kind="agent.unknown.event",
        source="unknown",
        payload={},
    )

    response = runtime.build_hint_for_event(event)

    assert response.answer == ""
    assert response.proposed_actions == ()
    assert response.diagnostics["code"] == "agent.hint_no_rule"


def test_runtime_prunes_stale_pending_hints_and_notifies_listeners():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    calls = []
    runtime.add_hint_queue_listener(lambda: calls.append(len(runtime.pending_hints())))
    runtime.publish_event(
        kind="agent.crash.report_available",
        source="crash",
        payload={"session_id": "session-1"},
        event_id="evt_stale_hint",
    )
    fresh = runtime.pending_hints()[0]
    stale = AgentHintCandidate(
        hint_id=fresh.hint_id,
        event_id=fresh.event_id,
        event_kind=fresh.event_kind,
        source=fresh.source,
        response=fresh.response,
        created_at="2026-06-17T10:00:00Z",
        status=fresh.status,
    )
    runtime._hint_queue.clear()
    runtime._hint_queue.append(stale)
    runtime._queued_hint_ids = {stale.hint_id}

    pruned = runtime.prune_stale_hints(
        max_age_seconds=60,
        now="2026-06-17T10:02:00Z",
    )

    assert pruned == (stale,)
    assert runtime.pending_hints() == ()
    assert calls[-1] == 0


def test_runtime_hint_queue_enqueues_deduplicates_and_consumes():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    event = runtime.publish_event(
        kind="agent.crash.report_available",
        source="crash",
        payload={"session_id": "session-1"},
        event_id="evt_crash",
    )

    queued = runtime.pending_hints()
    assert len(queued) == 1
    candidate = queued[0]
    duplicate = runtime.queue_hint_for_event(event)

    assert candidate is not None
    assert candidate.hint_id == "hint:evt_crash"
    assert candidate.status == "pending"
    assert candidate.category == "crash"
    assert candidate.priority == 95
    assert candidate.response.proposed_actions[0].kind == "crash.explain_latest_report"
    assert duplicate is None
    assert runtime.pending_hints() == (candidate,)

    consumed = runtime.consume_hint("hint:evt_crash")

    assert consumed is not None
    assert consumed.status == "consumed"
    assert consumed.category == "crash"
    assert consumed.priority == 95
    assert runtime.pending_hints() == ()


def test_runtime_auto_queues_hints_from_bound_signal_events():
    source = SimpleNamespace(update_failed=_FakeSignal())
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach_signal_source("updates", source)
    runtime.bind_signal(
        source_name="updates",
        signal_name="update_failed",
        event_kind="agent.updates.check_finished",
        payload_builder=lambda status: {"status": status},
    )

    source.update_failed.emit("failed")

    hints = runtime.pending_hints()
    assert len(hints) == 1
    assert hints[0].event_kind == "agent.updates.check_finished"
    assert hints[0].response.proposed_actions[0].kind == "updates.explain_check_result"


def test_runtime_coalesces_similar_pending_hints():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.publish_event(
        kind="agent.updates.check_finished",
        source="updates",
        payload={"status": "failed"},
        event_id="evt_group_1",
    )
    runtime.publish_event(
        kind="agent.updates.check_finished",
        source="updates",
        payload={"status": "failed"},
        event_id="evt_group_2",
    )

    hints = runtime.pending_hints()

    assert len(hints) == 1
    assert hints[0].event_id == "evt_group_1"
    assert hints[0].occurrence_count == 2
    assert hints[0].last_event_id == "evt_group_2"
    assert hints[0].group_key


def test_runtime_escalates_repeated_pending_hint_from_settings():
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {
                "ai_agent.proactive.repeat_escalation_count": 3,
                "ai_agent.proactive.repeat_priority_boost": 20,
            }
        )
    )
    for index in range(3):
        runtime.publish_event(
            kind="agent.updates.check_finished",
            source="updates",
            payload={"status": "failed"},
            event_id=f"evt_escalated_group_{index}",
        )

    hints = runtime.pending_hints()

    assert len(hints) == 1
    hint = hints[0]
    assert hint.occurrence_count == 3
    assert hint.priority == 75
    assert hint.response.diagnostics["repeated_hint"] is True
    assert hint.response.diagnostics["repeat_escalation_threshold"] == 3
    assert hint.response.diagnostics["repeat_priority_boost"] == 20
    assert hint.response.diagnostics["occurrence_count"] == 3
    assert hint.last_event_id == "evt_escalated_group_2"


def test_runtime_builds_pending_hint_digest():
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {
                "ai_agent.proactive.repeat_escalation_count": 2,
                "ai_agent.proactive.repeat_priority_boost": 10,
            }
        )
    )
    runtime.publish_event(
        kind="agent.updates.check_finished",
        source="updates",
        payload={"status": "failed"},
        event_id="evt_digest_updates_1",
    )
    runtime.publish_event(
        kind="agent.updates.check_finished",
        source="updates",
        payload={"status": "failed"},
        event_id="evt_digest_updates_2",
    )
    runtime.publish_event(
        kind="agent.crash.report_available",
        source="crash",
        payload={"report_id": "last"},
        event_id="evt_digest_crash",
    )

    digest = runtime.pending_hint_digest()

    assert digest["total"] == 2
    assert digest["categories"] == {"crash": 1, "updates": 1}
    assert digest["sources"] == {"crash": 1, "updates": 1}
    assert digest["max_priority"] == 95
    assert digest["repeated_count"] == 1
    assert digest["escalated_count"] == 1


def test_proactive_hint_popup_shows_hint_when_enabled():
    host = QWidget()
    anchor = QPushButton("AI", host)
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    popup = proactive_popup_ui.AgentProactiveHintPopup(
        parent=host,
        runtime=runtime,
        anchor_widget=anchor,
    )

    runtime.publish_event(
        kind="agent.crash.report_available",
        source="crash",
        payload={"report_id": "last"},
        event_id="evt_proactive_popup",
    )

    assert _wait_until(lambda: popup.isVisible())
    assert popup._hint is not None
    assert popup._hint.hint_id == "hint:evt_proactive_popup"
    assert "crash" in popup.meta_label.text()

    popup.close()


def test_proactive_hint_popup_respects_button_only_mode():
    host = QWidget()
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {"ai_agent.activation_mode": "button_only"}
        )
    )
    popup = proactive_popup_ui.AgentProactiveHintPopup(
        parent=host,
        runtime=runtime,
        anchor_widget=host,
    )

    runtime.publish_event(
        kind="agent.crash.report_available",
        source="crash",
        payload={"report_id": "last"},
        event_id="evt_button_only_popup",
    )

    assert popup.show_next_hint_if_allowed() is False
    assert popup.isVisible() is False
    assert runtime.pending_hints() == ()

    popup.close()


def test_proactive_hint_popup_respects_min_priority_setting():
    host = QWidget()
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {"ai_agent.proactive.min_priority": 90}
        )
    )
    popup = proactive_popup_ui.AgentProactiveHintPopup(
        parent=host,
        runtime=runtime,
        anchor_widget=host,
    )

    runtime.publish_event(
        kind="agent.updates.check_finished",
        source="updates",
        payload={"status": "failed"},
        event_id="evt_low_priority_popup",
    )

    assert runtime.pending_hints()
    assert popup.show_next_hint_if_allowed() is False
    assert popup.isVisible() is False

    popup.close()


def test_proactive_hint_popup_respects_cooldown_setting(monkeypatch):
    host = QWidget()
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {"ai_agent.proactive.cooldown_seconds": 60}
        )
    )
    popup = proactive_popup_ui.AgentProactiveHintPopup(
        parent=host,
        runtime=runtime,
        anchor_widget=host,
    )
    clock = {"value": 100.0}
    monkeypatch.setattr(
        proactive_popup_ui.time,
        "monotonic",
        lambda: clock["value"],
    )

    runtime.publish_event(
        kind="agent.crash.report_available",
        source="crash",
        payload={"report_id": "first"},
        event_id="evt_cooldown_first",
    )
    assert popup.show_next_hint_if_allowed() is True
    popup.dismiss_current()

    runtime.publish_event(
        kind="agent.dependencies.component_broken",
        source="dependencies",
        payload={"component_id": "ml.runtime"},
        event_id="evt_cooldown_second",
    )
    assert popup.show_next_hint_if_allowed() is False
    assert popup.isVisible() is False

    clock["value"] = 161.0

    assert popup.show_next_hint_if_allowed() is True
    assert popup._hint is not None
    assert popup._hint.hint_id == "hint:evt_cooldown_second"

    popup.close()


def test_proactive_hint_popup_snoozes_without_consuming_hint(monkeypatch):
    host = QWidget()
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {
                "ai_agent.proactive.cooldown_seconds": 1,
                "ai_agent.proactive.snooze_minutes": 2,
            }
        )
    )
    popup = proactive_popup_ui.AgentProactiveHintPopup(
        parent=host,
        runtime=runtime,
        anchor_widget=host,
    )
    clock = {"value": 100.0}
    monkeypatch.setattr(
        proactive_popup_ui.time,
        "monotonic",
        lambda: clock["value"],
    )

    runtime.publish_event(
        kind="agent.dependencies.component_broken",
        source="dependencies",
        payload={"component_id": "ml.runtime"},
        event_id="evt_snooze_popup",
    )
    assert popup.show_next_hint_if_allowed() is True
    assert popup._hint is not None

    popup.snooze_current()

    assert runtime.pending_hints()
    assert popup.isVisible() is False
    assert popup.show_next_hint_if_allowed() is False

    clock["value"] = 221.0

    assert popup.show_next_hint_if_allowed() is True
    assert popup._hint is not None
    assert popup._hint.hint_id == "hint:evt_snooze_popup"

    popup.close()


def test_proactive_hint_popup_meta_includes_pending_digest():
    host = QWidget()
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    popup = proactive_popup_ui.AgentProactiveHintPopup(
        parent=host,
        runtime=runtime,
        anchor_widget=host,
    )

    runtime.publish_event(
        kind="agent.crash.report_available",
        source="crash",
        payload={"report_id": "last"},
        event_id="evt_popup_digest_crash",
    )
    runtime.publish_event(
        kind="agent.dependencies.component_broken",
        source="dependencies",
        payload={"component_id": "ml.runtime"},
        event_id="evt_popup_digest_dependency",
    )

    assert popup.show_next_hint_if_allowed() is True
    digest = popup.tr("queue={total}; escalated={escalated}").format(total=2, escalated=0)
    assert digest in popup.meta_label.text()

    popup.close()


def test_proactive_hint_popup_opens_workspace_without_consuming_hint(monkeypatch):
    captured = {}
    host = QWidget()
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    popup = proactive_popup_ui.AgentProactiveHintPopup(
        parent=host,
        runtime=runtime,
        anchor_widget=host,
    )

    def _fake_open(parent, *, runtime, initial_task="", context=None, **kwargs):
        captured["parent"] = parent
        captured["runtime"] = runtime
        captured["initial_task"] = initial_task
        captured["context"] = context
        captured["kwargs"] = kwargs
        return "workspace"

    monkeypatch.setattr(
        proactive_popup_ui,
        "open_agent_workspace",
        _fake_open,
    )
    runtime.publish_event(
        kind="agent.dependencies.component_broken",
        source="dependencies",
        payload={"component_id": "ml.runtime"},
        subject="dependency:ml.runtime",
        event_id="evt_popup_workspace",
    )
    assert popup.show_next_hint_if_allowed() is True

    popup.open_workspace()

    assert captured["parent"] is host
    assert captured["runtime"] is runtime
    assert captured["kwargs"]["submit_initial_task"] is False
    assert "agent.dependencies.component_broken" in captured["initial_task"]
    assert captured["context"].source == "dependencies"
    assert captured["context"].competence == "dependencies"
    assert captured["context"].subject_type == "dependency"
    assert captured["context"].subject_id == "ml.runtime"
    assert captured["context"].metadata["entrypoint"] == "proactive_popup"
    assert len(runtime.pending_hints()) == 1

    popup.close()


def test_selector_proactive_popup_installer_is_idempotent():
    main_window = QWidget()
    main_window.settings_manager = _FakeSettingsManager()
    main_window.canvas_controller = None
    main_window.screen_capture_widget = None
    main_window.tools_panel = SimpleNamespace(assistant_btn=QPushButton("AI", main_window))

    popup = install_selector_proactive_hint_popup(main_window)
    same_popup = install_selector_proactive_hint_popup(main_window)

    assert same_popup is popup
    assert main_window.agent_proactive_hint_popup is popup
    assert popup._runtime is main_window.ai_agent_runtime

    popup.close()


def test_selector_agent_shortcut_follows_the_shared_shortcut_table(tmp_path):
    from screen_selector.selector.ui.tools.shortcut_catalog import get_shortcut_service
    from test_shortcut_service import SettingsAdapter

    main_window = QWidget()
    service = get_shortcut_service(SettingsAdapter(tmp_path / "keys.json"))
    main_window.settings_manager = _FakeSettingsManager()
    main_window.tools_panel = SimpleNamespace(shortcut_service=service)
    requests = []
    main_window._open_agent_workspace_safe = lambda *_args: requests.append(True)

    shortcut = install_selector_agent_shortcut(main_window)
    same_shortcut = install_selector_agent_shortcut(main_window)

    assert same_shortcut is shortcut
    assert shortcut.key() == QKeySequence("Ctrl+Shift+A")

    shortcut.activated.emit()

    assert requests == [True]
    assert service.apply({**service.bindings(), "selector.agent.open": "Ctrl+Alt+K"})[0]
    assert shortcut.key() == QKeySequence("Ctrl+Alt+K")


def test_settings_agent_remembers_its_own_dialogue(monkeypatch, tmp_path):
    """The general Agent window may be open: one saved choice for both refused the second window."""
    from ai_agent.chat import workspace_state
    from ai_agent.ui import workspace as workspace_ui

    created = {}

    class _Window:
        def __init__(self, **kwargs):
            created.update(kwargs)

        def follow_place(self):
            pass

    monkeypatch.setattr(workspace_ui, "AgentWorkspaceWindow", _Window)
    monkeypatch.setattr(workspace_ui, "show_agent_workspace", lambda window, **_kwargs: window)
    monkeypatch.setattr(workspace_state, "default_workspace_state_path", lambda: tmp_path / "workspace_state.json")
    main_window = QWidget()
    main_window.settings_manager = _FakeSettingsManager()

    window = settings_agent_ui.open_settings_agent_workspace(main_window)

    assert isinstance(window, _Window)
    assert created["state_store"].path == tmp_path / "settings_workspace_state.json"


def test_runtime_hint_queue_listener_reports_queue_changes():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    calls = []
    runtime.add_hint_queue_listener(lambda: calls.append(len(runtime.pending_hints())))

    event = runtime.publish_event(
        kind="agent.crash.report_available",
        source="crash",
        payload={"session_id": "session-1"},
        event_id="evt_listener",
    )
    runtime.queue_hint_for_event(event)
    runtime.consume_hint("hint:evt_listener")
    runtime.publish_event(
        kind="agent.updates.check_finished",
        source="updates",
        payload={"status": "failed"},
        event_id="evt_listener_2",
    )
    runtime.clear_hints()

    assert calls == [1, 0, 1, 0]


def test_runtime_hint_queue_listener_errors_are_explicit_diagnostics():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    calls = []

    def _broken_listener():
        calls.append("broken")
        raise RuntimeError("listener failed")

    runtime.add_hint_queue_listener(_broken_listener)
    runtime.add_hint_queue_listener(lambda: calls.append("ok"))

    runtime.publish_event(
        kind="agent.crash.report_available",
        source="crash",
        payload={"session_id": "session-1"},
        event_id="evt_listener_error",
    )

    errors = runtime.recent_hint_queue_errors()
    assert calls == ["broken", "ok"]
    assert len(errors) == 1
    assert errors[0]["code"] == "agent.runtime.hint_queue_listener_failed"
    assert "listener failed" in errors[0]["message"]


def test_runtime_hint_queue_ignores_suppressed_hints():
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {"ai_agent.activation_mode": "button_only"}
        )
    )
    runtime.publish_event(
        kind="agent.crash.report_available",
        source="crash",
        payload={"report_id": "last"},
        event_id="evt_suppressed_hint",
    )

    assert runtime.pending_hints() == ()


def test_runtime_hint_queue_can_clear_pending_hints():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.publish_event(
        kind="agent.i18n.language_changed",
        source="i18n",
        payload={"language": "en_US"},
        event_id="evt_lang",
    )

    queued = runtime.pending_hints(limit=1)
    assert len(queued) == 1
    candidate = queued[0]

    assert candidate is not None
    assert runtime.pending_hints(limit=1) == (candidate,)
    runtime.clear_hints()
    assert runtime.pending_hints() == ()
    assert runtime.pending_hint_digest()["total"] == 0
