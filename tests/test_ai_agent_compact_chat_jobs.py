"""Observe existing receipt/job lifetimes without extra owner calls."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QLineEdit, QWidget

from ai_agent.contracts import ActionRequest, ActionResult, ActionSpec, ActionStatus
from tests.test_ai_agent_compact_chat import _canvas_receipt, _send, surface


def _job_owner(window, runtime, monkeypatch, kind, outputs):
    calls, cancelled = [], []
    def apply(request, spec):
        calls.append(dict(request.input_payload))
        return ActionResult(ActionStatus.APPLIED, kind, spec.competence, output_payload=outputs.pop(0))
    owner = SimpleNamespace(apply=apply, cancel_owned_handoff=cancelled.append,
                            cancel_owned_run=cancelled.append)
    spec = ActionSpec(kind, "cv" if kind.startswith("cv.") else "codegen", "Owned job", adapter_key="job_owner")
    registry = runtime.action_router.registry
    original_get = registry.get
    monkeypatch.setattr(registry, "get", lambda key: spec if key == kind else original_get(key))
    runtime.action_router.adapters["job_owner"] = owner
    runtime.settings_access = SimpleNamespace(
        load=lambda: SimpleNamespace(enabled=True), competence_enabled=lambda _: True,
    )
    return window._delegated_execution.waiter, calls, cancelled


def _approve_job(window, waiter, kind, output, *, status=ActionStatus.APPLIED):
    request = ActionRequest(kind, input_payload={"saved_receipt": dict(output["saved_receipt"])}
                            if kind == "project.handoff_to_code" else {})
    window._task_state.phase = "awaiting_confirmation"
    window._task_state.pending_action_ids = {request.request_id}
    result = ActionResult(status, kind, "cv" if kind.startswith("cv.") else "codegen", output_payload=output)
    if status == ActionStatus.APPLIED:
        assert window._task_state.decide(request.request_id, decision="approved", result=result)
    window._delegated_execution.observe_applied(request, result)
    # Poll explicitly in this component test; production keeps its existing
    # 750 ms owner cadence. The compact controller has its own visibility watch.
    waiter._timer.stop()
    return request


def test_canvas_phase_holds_for_its_cv_job_and_releases_on_observed_completion(surface, qtbot, monkeypatch):
    _selector, _target, window, runtime = surface
    _send(qtbot, window, compact=False)
    waiter, calls, _cancelled = _job_owner(window, runtime, monkeypatch, "cv.run_status", [
        {"state": "running"}, {"state": "completed", "job_id": "cv-owned"},
    ])
    _approve_job(window, waiter, "cv.run_current", {"job_id": "cv-owned"})
    assert waiter.active and not window._compact_chat.compact
    _canvas_receipt(qtbot, window)
    qtbot.waitUntil(lambda: not window._action_presentation.active)
    assert window._compact_chat.compact and not window.isVisible()
    waiter._poll()
    window._compact_chat._refresh()
    assert len(calls) == 1 and window._compact_chat.compact
    waiter._poll()
    qtbot.waitUntil(lambda: not window._compact_chat.compact)
    assert window.isVisible() and len(calls) == 2 and not waiter.active


def test_code_phase_requires_successful_receipt_and_waits_past_dispatch_and_acceptance(surface, qtbot, monkeypatch):
    _selector, _target, window, runtime = surface
    _send(qtbot, window, compact=False)
    waiter, calls, cancelled = _job_owner(window, runtime, monkeypatch, "project.handoff_status", [
        {"observed_state": "dispatching"},
        {"observed_state": "pending", "delivery_id": "owned", "adapter_profile_id": "codex_cli_managed"},
        {"observed_state": "adapter_accepted", "delivery_id": "owned", "adapter_profile_id": "codex_cli_managed"},
        {"observed_state": "terminal", "delivery_id": "owned", "adapter_profile_id": "codex_cli_managed"},
    ])
    output = {"dispatch_token": "dispatch", "saved_receipt": {"generation_id": "saved"}}
    _approve_job(window, waiter, "project.handoff_to_code", output, status=ActionStatus.BLOCKED)
    assert not waiter.active and window.isVisible() and not window._compact_chat.compact
    _approve_job(window, waiter, "project.handoff_to_code", output)
    assert waiter.active and window._compact_chat.compact and not window.isVisible()
    assert window._compact_chat.overlay.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    for expected_calls in range(1, 4):
        waiter._poll()
        window._compact_chat._refresh()
        window._compact_chat.apply_settings()
        assert len(calls) == expected_calls and waiter.active and window._compact_chat.compact
    waiter._poll()
    qtbot.waitUntil(lambda: not window._compact_chat.compact)
    assert window.isVisible() and len(calls) == 4 and not cancelled
    assert not window._compact_chat.overlay.windowFlags() & Qt.WindowType.WindowStaysOnTopHint


def test_late_settlement_does_not_reveal_newer_job_and_manual_compact_survives_idle(surface, qtbot, monkeypatch):
    _selector, _target, window, runtime = surface
    _send(qtbot, window, compact=False)
    waiter, calls, _cancelled = _job_owner(window, runtime, monkeypatch, "project.handoff_status", [])
    _approve_job(window, waiter, "project.handoff_to_code", {"delivery_id": "first", "saved_receipt": {}})
    first = waiter.observation
    waiter.start("project.handoff_status", {"delivery_id": "second", "saved_receipt": {}})
    waiter._timer.stop()
    second = waiter.observation
    assert first["generation"] != second["generation"]
    window._compact_chat.job_settled(first)
    qtbot.wait(1)
    assert window._compact_chat.compact and window._compact_chat._job["arguments"]["delivery_id"] == "second"
    window._compact_chat.compact_manually()
    waiter.cancel()
    qtbot.wait(1)
    assert window._compact_chat.compact and not calls
    window._compact_chat.require_attention()
    assert window.isVisible() and not window._compact_chat.compact


def _code_dialog(selector, qtbot, delivery_id, *, generation="saved"):
    # It is an existing view selected from the Selector's own registry, with
    # the same immutable Code delivery/session fields as CodexSessionDialog.
    dialog = QWidget()
    dialog.setObjectName("codexSessionDialog")
    dialog.setGeometry(55, 55, 430, 300)
    dialog.session = SimpleNamespace(
        claimed=SimpleNamespace(delivery=SimpleNamespace(delivery_id=delivery_id)),
        preparation=SimpleNamespace(intent=SimpleNamespace(task=SimpleNamespace(project_id="project", generation_id=generation))),
    )
    qtbot.addWidget(dialog)
    selector._codex_session_dialogs = [*getattr(selector, "_codex_session_dialogs", []), dialog]
    dialog.show()
    qtbot.waitExposed(dialog)
    return dialog


def test_exact_code_host_remains_visible_with_selector_minimized_and_host_close_preserves_task(surface, qtbot, monkeypatch):
    selector, _target, window, runtime = surface
    _send(qtbot, window, compact=False)
    waiter, calls, cancelled = _job_owner(window, runtime, monkeypatch, "project.handoff_status", [])
    exact = _code_dialog(selector, qtbot, "owned")
    _code_dialog(selector, qtbot, "foreign")
    _code_dialog(selector, qtbot, "owned", generation="old")
    _approve_job(window, waiter, "project.handoff_to_code", {
        "delivery_id": "owned", "saved_receipt": {"project_id": "project", "generation_id": "saved"},
    })
    controller = window._compact_chat
    assert controller._owner is selector and controller._host is exact
    assert controller.overlay.parentWidget() is exact and controller.overlay.isVisible()
    assert exact.screen().availableGeometry().contains(controller.overlay.geometry())
    selector.showMinimized()
    controller._refresh()
    assert controller.compact and controller.overlay.isVisible()
    exact.close()
    qtbot.waitUntil(lambda: not controller.compact)
    assert window.isVisible() and window.is_chat_busy() and waiter.active
    assert not calls and not cancelled and window._task_state.phase == "awaiting_job"


def test_maximized_code_host_keeps_small_overlay_outside_known_focus_control(surface, qtbot, monkeypatch):
    selector, _target, window, runtime = surface
    _send(qtbot, window, compact=False)
    waiter, calls, _cancelled = _job_owner(window, runtime, monkeypatch, "project.handoff_status", [])
    host = _code_dialog(selector, qtbot, "owned")
    host.showMaximized()
    qtbot.waitUntil(host.isMaximized)
    _approve_job(window, waiter, "project.handoff_to_code", {
        "delivery_id": "owned", "saved_receipt": {"project_id": "project", "generation_id": "saved"},
    })
    controller, overlay = window._compact_chat, window._compact_chat.overlay
    assert controller.compact and overlay.isVisible() and controller._host is host
    bounds = host.screen().availableGeometry()
    assert bounds.contains(overlay.geometry()) and overlay.width() <= overlay.sizeHint().width()
    focus = QLineEdit(host)
    focus.setGeometry(QRect(host.mapFromGlobal(overlay.geometry().topLeft()), overlay.size()))
    focus.show()
    focus.setFocus()
    assert host.focusWidget() is focus
    controller._refresh()
    avoid = QRect(focus.mapToGlobal(QPoint()), focus.size())
    assert controller.compact and overlay.isVisible() and not overlay.geometry().intersects(avoid)
    assert not calls and waiter.active


@pytest.mark.parametrize("ending", ["failure", "stop", "question"])
def test_code_failure_stop_and_question_restore_access_without_another_owner_poll(surface, qtbot, monkeypatch, ending):
    _selector, _target, window, runtime = surface
    _send(qtbot, window, compact=False)
    waiter, calls, cancelled = _job_owner(window, runtime, monkeypatch, "project.handoff_status", [
        {"observed_state": "dispatch_failed"},
    ])
    _approve_job(window, waiter, "project.handoff_to_code", {"dispatch_token": "owned", "saved_receipt": {}})
    if ending == "failure":
        waiter._poll()
        assert len(calls) == 1 and window._task_state.phase == "blocked"
    elif ending == "stop":
        window.stop_task()
        assert not calls and window._task_state.phase == "cancelled"
    else:
        window._compact_chat.require_attention()
        assert not calls and waiter.active and not cancelled
    qtbot.waitUntil(lambda: not window._compact_chat.compact)
    assert window.isVisible()
