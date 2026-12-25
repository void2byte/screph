"""Offline contracts only; these checks never qualify Desktop or start a model."""
from copy import deepcopy
import json
from threading import Event, RLock
from types import SimpleNamespace

import pytest

from application_test_lab.agent_codex_desktop import DesktopDeadlines, SCENARIO_ID, _TimedCallEvidence, task_prompt
from application_test_lab.agent_codex_desktop_evidence import DesktopCallEvidence, verify_desktop_flow
from application_test_lab.catalog import scenario_catalog
from application_test_lab.plans import RunPlan
from runtime.agent_hosts.mcp_server import McpToolResult


def test_desktop_scenario_requires_explicit_allowance_and_has_finite_deadline():
    definition = next(row for row in scenario_catalog() if row.scenario_id == SCENARIO_ID)
    assert not definition.default_selected
    parameters = RunPlan((SCENARIO_ID,)).validated().parameters[SCENARIO_ID]
    assert parameters["allow_external_desktop"] is False
    assert parameters["timeout_seconds"] == 540
    assert parameters["operator_startup_seconds"] == 1800
    assert parameters["operator_review_seconds"] == 600
    for seconds in (299, 601):
        with pytest.raises(ValueError):
            RunPlan((SCENARIO_ID,), {SCENARIO_ID: {"timeout_seconds": seconds}}).validated()
    for key, invalid in (("operator_startup_seconds", 1801), ("operator_review_seconds", 601)):
        with pytest.raises(ValueError):
            RunPlan((SCENARIO_ID,), {SCENARIO_ID: {key: invalid}}).validated()
    prompt = task_prompt("target-1")
    assert "target-1" in prompt and "3 пикселя" in prompt and "4 пикселя" in prompt
    assert not any(word in prompt for word in ("screph_", "inspect_objects", "move_objects", "80", "70", "160", "130"))


def test_call_observer_preserves_actual_mcp_result_and_excludes_private_context():
    result = McpToolResult(({"type": "text", "text": json.dumps({"request_id": "request-1",
        "task_memory": {"decisions": []}, "private": "do-not-record", "bearer": "secret"})},))

    class Session:
        request = SimpleNamespace(request_id="request-1")
        bundle = object()

        def call(self, name, arguments):
            assert name == "screph_context" and arguments == {}
            return result

    session = Session()
    session.server = SimpleNamespace(_state=RLock(), _active_callbacks=0, _call_callback=session.call)
    evidence = DesktopCallEvidence("target-1")
    assert evidence.attach(session)
    assert session.server._call_callback("screph_context", {}) is result
    rows = evidence.snapshot()
    assert rows[0]["context_request_id"] == "request-1"
    assert "secret" not in json.dumps(rows) and "do-not-record" not in json.dumps(rows)
    assert not evidence.attach(session)  # Never overwrite another callback.


def test_operator_trust_wait_does_not_spend_model_time_and_calls_cannot_refresh_it():
    now = [0]
    deadlines = DesktopDeadlines(startup_seconds=1800, model_seconds=540, review_seconds=600, clock=lambda: now[0])
    now[0] = 700
    assert deadlines.remaining() == 1100  # More than the previous whole-run 540 s.
    assert deadlines.snapshot()["stage"] == "operator_startup"
    deadlines.observe_call_started()
    assert deadlines.remaining() == 540
    now[0] = 900
    deadlines.observe_call_started()
    assert deadlines.remaining() == 340
    now[0] = 1240
    with pytest.raises(TimeoutError, match="model_work"):
        deadlines.remaining()


@pytest.mark.parametrize("late_call", [False, True])
def test_startup_is_finite_even_if_a_late_first_call_arrives(late_call):
    now = [0]
    deadlines = DesktopDeadlines(startup_seconds=1800, model_seconds=540, review_seconds=600, clock=lambda: now[0])
    now[0] = 1801
    if late_call:
        deadlines.observe_call_started()
    with pytest.raises(TimeoutError, match="operator_startup"):
        deadlines.remaining()


def test_review_has_own_finite_budget_and_does_not_reset_remaining_model_work():
    now = [0]
    deadlines = DesktopDeadlines(startup_seconds=1800, model_seconds=540, review_seconds=600, clock=lambda: now[0])
    now[0] = 1000
    deadlines.observe_call_started()
    now[0] = 1100
    deadlines.begin_review()
    now[0] = 1699
    assert deadlines.remaining() == 1
    deadlines.observe_call_started()  # Status polling is no heartbeat extension.
    deadlines.end_review()
    assert deadlines.remaining() == 440
    with pytest.raises(RuntimeError, match="already consumed"):
        deadlines.begin_review()
    now[0] += 440
    with pytest.raises(TimeoutError, match="model_work"):
        deadlines.remaining()


def test_review_timeout_and_absolute_total_deadline_remain_bounded():
    now = [0]
    deadlines = DesktopDeadlines(startup_seconds=1800, model_seconds=540, review_seconds=600, clock=lambda: now[0])
    deadlines.observe_call_started()
    deadlines.begin_review()
    now[0] = 600
    with pytest.raises(TimeoutError, match="operator_review"):
        deadlines.remaining()
    assert deadlines.total_deadline == 2940


def test_postqualification_hold_has_finite_budget_after_success_near_model_deadline():
    now = [0]
    deadlines = DesktopDeadlines(startup_seconds=1800, model_seconds=540, review_seconds=600, clock=lambda: now[0])
    deadlines.observe_call_started()
    now[0] = 535
    assert deadlines.remaining() == 5  # Enough to finish primary checks, less than the 60 s hold.
    deadlines.begin_postqualification()
    original_deadline = deadlines.postqualification_deadline
    now[0] += 60
    assert deadlines.remaining() == 120
    assert deadlines.total_remaining() == 120
    assert deadlines.snapshot()["stage"] == "postqualification"
    assert deadlines.first_call == 0 and deadlines.model_seconds == 540
    assert deadlines.total_deadline == 2940
    with pytest.raises(RuntimeError, match="already started"):
        deadlines.begin_postqualification()
    assert deadlines.postqualification_deadline == original_deadline
    now[0] = original_deadline
    with pytest.raises(TimeoutError, match="postqualification"):
        deadlines.remaining()


def test_expired_primary_model_deadline_cannot_become_postqualification():
    now = [0]
    deadlines = DesktopDeadlines(startup_seconds=1800, model_seconds=540, review_seconds=600, clock=lambda: now[0])
    deadlines.observe_call_started()
    now[0] = 540
    with pytest.raises(TimeoutError, match="model_work"):
        deadlines.begin_postqualification()
    assert deadlines.postqualification_deadline is None


def test_finish_owns_second_session_before_first_ready_poll_and_waits_for_dynamic_bundle(tmp_path, monkeypatch, qapp):
    from application_test_lab import agent_codex_desktop as scenario

    pending, restored = [], []
    probe_cancelled, probe_done = Event(), Event()
    a_closed, b_closed = Event(), Event()
    a_closed.set()
    b_state = {"cleaning": True}
    a = SimpleNamespace(closed=a_closed, _cleanup_thread=SimpleNamespace(is_alive=lambda: False),
                        bundle=SimpleNamespace(connection_path=tmp_path / "a-removed.json",
                                               registration_path=tmp_path / "a-pointer-removed.json"))
    b = SimpleNamespace(closed=b_closed, _cleanup_thread=SimpleNamespace(is_alive=lambda: b_state["cleaning"]),
                        bundle=None)
    slot = SimpleNamespace(external=b)

    def stop_task():
        assert slot.external is b
        b.closed.set()
        slot.external = None

    window = SimpleNamespace(_chat_execution=slot, _task_state=SimpleNamespace(phase="running"),
                             stop_task=stop_task, close=lambda: restored.append("window closed"))
    ex = scenario.CodexDesktopExecution(SimpleNamespace(workspace_root=tmp_path), parameters={})
    state = dict(done=False, window=window, session=a, _shared_followup=True,
        shared_probe=SimpleNamespace(cancel=probe_cancelled.set, done=probe_done),
        _stop_deadline=None, _finish_outcome=None, connection_path=a.bundle.connection_path,
        final_evidence={}, timer=SimpleNamespace(stop=lambda: None), checkpoint=lambda *args: None,
        context=SimpleNamespace(session_tainted=False))
    for name, value in state.items():
        setattr(ex, name, value)
    monkeypatch.setattr(scenario, "monotonic", lambda: 0)
    monkeypatch.setattr(scenario.QTimer, "singleShot", lambda _delay, callback: pending.append(callback))
    monkeypatch.setattr(scenario, "isValid", lambda _window: True)
    monkeypatch.setattr(scenario.LiveJourneyExecution, "_finish", lambda *_args, **_kwargs: restored.append("fixture restored"))

    # B was launched by the click, but second_ready has not replaced ex.session=A yet.
    ex._finish("Live journey cancelled")
    assert ex.session is b and b.closed.is_set() and probe_cancelled.is_set()
    assert restored == [] and len(pending) == 1

    # The cancelled launch publishes its bundle before its cleanup join completes.
    connection, registration = tmp_path / "b-descriptor.json", tmp_path / "b-registration.json"
    connection.write_text("private", encoding="utf-8")
    registration.write_text("pointer", encoding="utf-8")
    b.bundle = SimpleNamespace(connection_path=connection, registration_path=registration)
    b_state["cleaning"] = False
    pending.pop(0)()
    assert restored == [] and len(pending) == 1
    connection.unlink()
    probe_done.set()
    pending.pop(0)()
    assert restored == [] and len(pending) == 1  # Its routing pointer is also part of revocation.
    registration.unlink()
    pending.pop(0)()
    assert not pending and restored == ["window closed", "fixture restored"]
    assert not ex.context.session_tainted
    assert ex.final_evidence["external_cleanup"] == {
        "drained": True, "connection_revoked": True, "desktop_closed_by_scenario": False,
        "shared_stdio_drained": True, "registration_revoked": True}


def test_model_timer_starts_on_entry_to_actual_callback_before_its_result():
    now = [0]
    deadlines = DesktopDeadlines(startup_seconds=1800, model_seconds=540, review_seconds=600, clock=lambda: now[0])
    result = {"status": "completed"}

    class Session:
        request = SimpleNamespace(request_id="request-1")
        bundle = object()

        def call(self, name, arguments):
            assert deadlines.snapshot()["stage"] == "model_work"
            now[0] += 25
            assert deadlines.remaining() == 515
            return result

    session = Session()
    session.server = SimpleNamespace(_state=RLock(), _active_callbacks=0, _call_callback=session.call)
    evidence = _TimedCallEvidence("target-1", deadlines)
    assert evidence.attach(session)
    now[0] = 1000
    assert session.server._call_callback("screph_status", {}) is result
    assert deadlines.first_call == 1000


def test_checkpoint_publishes_label_and_path_without_interrupting_cleanup(tmp_path):
    from application_test_lab.agent_codex_desktop import CodexDesktopExecution

    progress = []
    execution = SimpleNamespace(_last_checkpoint=0, _checkpoint_label="", output=tmp_path,
        window=SimpleNamespace(_task_state=SimpleNamespace(phase="idle")), observer=None,
        deadlines=DesktopDeadlines(startup_seconds=1800, model_seconds=540, review_seconds=600),
        first_request="", continued_request="", final_evidence={},
        progress=SimpleNamespace(emit=lambda *args: progress.append(args)))
    for label in ("Ready for Desktop", "Stopping before Canvas restoration"):
        CodexDesktopExecution.checkpoint(execution, label)
        saved = json.loads((tmp_path / "checkpoint.json").read_text(encoding="utf-8"))
        assert saved["checkpoint"] == label
        assert execution.final_evidence["checkpoint"] == label
        assert execution.final_evidence["checkpoint_path"] == str(tmp_path / "checkpoint.json")
    assert len(progress) == 2


def test_setup_enables_the_agent_and_waits_for_its_button():
    from application_test_lab import agent_codex_desktop as scenario

    preserved, visible = [], []
    selector = SimpleNamespace(agents_button=SimpleNamespace(isVisible=lambda: bool(visible)),
        settings_manager=SimpleNamespace(get_setting=lambda key: False))
    ex = SimpleNamespace(selector=selector, canvas=SimpleNamespace(elements_map={}, features_map={}, edges_map={}),
        audit=SimpleNamespace(watch=lambda name, reader: reader()),
        preserve_setting=lambda key, value: preserved.append((key, value)),
        remaining=lambda: 540, wait=lambda predicate, *args: predicate)
    flow = scenario._journey(ex)
    condition = next(flow)
    assert not condition()
    visible.append(True)
    assert condition() and ("ai_agent.enabled", True) in preserved
    flow.close()


@pytest.mark.parametrize("visible,busy,external,accepted", [
    (False, False, None, True), (True, False, None, False),
    (False, True, None, False), (False, False, object(), False),
])
def test_launcher_reuses_only_closed_idle_cached_workspace(monkeypatch, visible, busy, external, accepted):
    from application_test_lab import agent_codex_desktop as scenario
    from application_test_lab.journeys.base import PrerequisiteUnavailable
    cached = SimpleNamespace(isVisible=lambda: visible, is_chat_busy=lambda: busy,
                             _chat_execution=SimpleNamespace(external=external))
    selector = SimpleNamespace(ai_agent_workspace=cached, agents_button=SimpleNamespace(isVisible=lambda: True),
        settings_manager=SimpleNamespace(get_setting=lambda key: True))
    ex = SimpleNamespace(selector=selector, canvas=SimpleNamespace(elements_map={}, features_map={}, edges_map={}),
        audit=SimpleNamespace(watch=lambda *args: None), preserve_setting=lambda *args: None,
        defer=lambda *args: None, remaining=lambda: 540, wait=lambda predicate, *args: predicate)
    monkeypatch.setattr(scenario, "isValid", lambda window: True)
    flow = scenario.prepare_agent_launcher(ex)
    if accepted:
        assert next(flow)()
        flow.close()
    else:
        with pytest.raises(PrerequisiteUnavailable, match="отзыва"):
            next(flow)


def test_cached_workspace_creates_new_conversation_and_checks_empty_history(monkeypatch):
    from application_test_lab import agent_codex_desktop as scenario
    toggle = object()
    store = SimpleNamespace(session_id="old", load_messages=lambda **kwargs: [])
    mode = SimpleNamespace(findData=lambda value: 0, setCurrentIndex=lambda value: None)
    window = SimpleNamespace(store=store, is_chat_busy=lambda: False,
        _chat_execution=SimpleNamespace(external=None),
        views=SimpleNamespace(history_panel=SimpleNamespace(
            new_button=SimpleNamespace(isVisible=lambda: True, isEnabled=lambda: True), toggle_button=toggle),
            task_mode_combo=mode))
    new_button = window.views.history_panel.new_button
    selector = SimpleNamespace(ai_agent_workspace=window, agents_button=object())
    clicks = []
    def click(widget, _button):
        clicks.append(widget)
        if widget is new_button:
            store.session_id = "fresh"
    monkeypatch.setattr(scenario.QTest, "mouseClick", click)
    ex = SimpleNamespace(selector=selector, remaining=lambda: 540,
                         wait=lambda predicate, *args: predicate, final_evidence={})
    for condition in scenario.open_fresh_agent(ex):
        assert condition()
    assert store.session_id == "fresh" and clicks[-1] is new_button
    assert ex.final_evidence["fresh_conversation"]["empty_history"] is True


def _flow():
    before = {"x": 10, "y": 20, "w": 30, "h": 40}
    after = {**before, "x": 13, "y": 24}
    tools = ["canvas.inspect_objects", "canvas.move_objects"]
    rows = [
        {"name": "screph_context", "request_id": "first", "context_request_id": "first"},
        {"name": "screph_catalog", "request_id": "first", "tools": tools},
        {"name": "screph_call", "tool": "canvas.inspect_objects", "request_id": "first",
         "status": "applied", "revision": "a", "objects": [{"id": "1", "bbox": before}]},
        {"name": "screph_call", "tool": "canvas.move_objects", "request_id": "first", "status": "preview",
         "move": {"targets": [{"object_kind": "element", "id": "1"}], "dx": 3, "dy": 4, "expected_revision": "a"}},
        {"name": "screph_context", "request_id": "next", "context_request_id": "next",
         "decisions": [{"kind": "canvas.move_objects", "decision": "approved", "status": "applied"}]},
        {"name": "screph_catalog", "request_id": "next", "tools": tools},
        {"name": "screph_call", "tool": "canvas.inspect_objects", "request_id": "next",
         "status": "applied", "revision": "b", "objects": [{"id": "1", "bbox": after}]},
        {"name": "screph_finish", "request_id": "next", "status": "completed",
         "answer": {"object_id": "1", "bbox": after, "request_id": "next"}},
    ]
    return rows, dict(target_id="1", before=before, after=after, first_request="first", continued_request="next")


def test_evidence_accepts_exact_read_review_continuation_and_actual_geometry():
    rows, expected = _flow()
    verify_desktop_flow(rows, **expected)


@pytest.mark.parametrize("defect", ["missing_fresh_read", "repeated_move", "stale_request", "phantom_receipt", "invented_bbox"])
def test_evidence_rejects_missing_or_invented_owner_proof(defect):
    rows, expected = _flow()
    rows = deepcopy(rows)
    if defect == "missing_fresh_read":
        rows.pop(6)
    elif defect == "repeated_move":
        rows.insert(4, deepcopy(rows[3]))
    elif defect == "stale_request":
        rows[6]["request_id"] = "first"
    elif defect == "phantom_receipt":
        rows[4]["decisions"][0]["status"] = "preview"
    else:
        rows[-1]["answer"]["bbox"]["x"] += 1
    with pytest.raises(AssertionError):
        verify_desktop_flow(rows, **expected)
