"""Reviewed canonical history, including the real external HTTP owner path."""

from dataclasses import replace
import pytest
from jsonschema import Draft202012Validator, ValidationError

from ai_agent.adapters.canvas_history import CanvasHistoryAgentAdapter, canvas_history_specs
from ai_agent.contracts import ActionRequest, ActionRiskLevel, ActionStatus
from ai_agent.chat.task_state import AgentTaskState
from ai_agent.external.client import ScrephClient
from ai_agent.external.session import ExternalAgentSession
from screen_selector.selector.application.change_author import AuthorKind, ChangeAuthor, changing_as
from screen_selector.selector.application.element_commands import ElementCommandError
from screen_selector.selector.application.undo.project_command import TransitionDirection
from screen_selector.selector.application.undo.project_undo_service import (
    ProjectOperationResult, ProjectOperationStatus, ProjectUndoService,
)
from tests.test_selector_project_undo_service import _Behavior, _SetValueCommand
from tests.test_ai_agent_element_commands import commands
from tests.test_ai_agent_canvas_geometry import geometry, request as geometry_request, preview_apply
from tests.test_agent_external_session import isolated_external_environment, remote, payload, drain


def _spec(kind):
    return next(spec for spec in canvas_history_specs() if spec.kind == kind)


@pytest.fixture
def navigation(commands, geometry):
    registry = commands.runtime.action_router.registry
    for spec in canvas_history_specs():
        if registry.get(spec.kind) is None:
            registry.register(spec)
    adapter = CanvasHistoryAgentAdapter(commands.canvas, element_commands=commands.service)
    commands.runtime.action_router.adapters[adapter.key] = adapter
    return adapter


def _move(commands, geometry, dx=2):
    action = geometry_request(commands, "canvas.move_objects",
        targets=[{"object_kind": "element", "id": "2"}], dx=dx, dy=3)
    return preview_apply(geometry, action)


def _inspect(commands, navigation, **arguments):
    result = navigation.apply(ActionRequest("canvas.inspect_history", arguments, commands.context),
                              _spec("canvas.inspect_history"))
    assert result.status is ActionStatus.APPLIED, result
    return result.output_payload


def _prepare(commands, navigation, direction="undo"):
    inspected = _inspect(commands, navigation)
    action = ActionRequest(f"canvas.{direction}", {
        "history_ref": inspected["history_ref"], "expected_revision": inspected["revision"],
        "entry_id": inspected[f"{direction}_entry_id"],
    }, commands.context)
    result = navigation.preview(action, _spec(action.kind))
    assert result.status is ActionStatus.PREVIEW, result
    assert result.preview_token and result.requires_confirmation
    return replace(action, confirmed=True, preview_token=result.preview_token), result


def test_finite_history_catalog_keeps_mutations_reviewed():
    for spec in canvas_history_specs():
        Draft202012Validator.check_schema(spec.input_schema)
        assert spec.input_schema["additionalProperties"] is False
        if spec.kind != "canvas.inspect_history":
            assert spec.risk_level is ActionRiskLevel.DESTRUCTIVE
            assert spec.permission_required
            with pytest.raises(ValidationError):
                Draft202012Validator(spec.input_schema).validate({"entry_id": "invented"})


def test_an_agent_reads_who_has_made_each_step(commands, geometry, navigation):
    _move(commands, geometry)
    with changing_as(ChangeAuthor(AuthorKind.AGENT, "Claude Code")):
        _move(commands, geometry)
    entries = _inspect(commands, navigation)["entries"]
    said = {entry["index"]: entry.get("authors") for entry in entries}
    assert [said[index] for index in sorted(said)] == [None, ["person"], ["agent: Claude Code"]]


def test_exact_reviewed_undo_redo_preserves_one_stack(commands, geometry, navigation):
    before = commands.canvas.elements_cache["2"].geometry_v1.bounds
    _move(commands, geometry)
    after = commands.canvas.elements_cache["2"].geometry_v1.bounds
    undo, preview = _prepare(commands, navigation)
    index = commands.history.stack.index()
    assert preview.preview_payload["from_entry_id"] == commands.history.current_entry_id()
    assert commands.history.stack.index() == index
    result = navigation.apply(undo, _spec(undo.kind))
    assert result.status is ActionStatus.APPLIED, result
    assert commands.canvas.elements_cache["2"].geometry_v1.bounds == before
    assert commands.history.stack.count() == 1 and commands.history.stack.index() == 0
    assert navigation.apply(undo, _spec(undo.kind)).error_code == "agent.canvas.preview_expired"
    redo, _ = _prepare(commands, navigation, "redo")
    assert navigation.apply(redo, _spec(redo.kind)).status is ActionStatus.APPLIED
    assert commands.canvas.elements_cache["2"].geometry_v1.bounds == after
    assert commands.history.stack.count() == 1 and commands.history.stack.index() == 1


@pytest.mark.parametrize("change", ["command", "undo_redo", "markup", "project",
                                    "generation", "service", "missing", "quarantine"])
def test_changed_project_history_cannot_undo_foreign_step(commands, geometry, navigation, change):
    _move(commands, geometry)
    commands.canvas.data_manager.current_project_id = "project-A"
    undo, _ = _prepare(commands, navigation)
    if change == "command":
        _move(commands, geometry, dx=1)
    elif change == "undo_redo":
        assert commands.history.undo().ok and commands.history.redo().ok
    elif change == "markup":
        commands.canvas.elements_cache["2"].name = "Manual mutation"
    elif change == "project":
        commands.canvas.data_manager.current_project_id = "project-B"
    elif change == "generation":
        commands.history.reset_for_document(1, initially_clean=True)
    elif change == "service":
        commands.canvas.main_window_logic.project_undo_service = ProjectUndoService(project_generation=0)
    elif change == "missing":
        commands.canvas.main_window_logic.project_undo_service = None
    else:
        commands.history.quarantine_document("Injected uncertain state")
    before = commands.canvas.elements_cache["2"].geometry_v1.bounds
    index = commands.history.stack.index()
    result = navigation.apply(undo, _spec(undo.kind))
    assert result.status is ActionStatus.BLOCKED, result
    assert commands.canvas.elements_cache["2"].geometry_v1.bounds == before
    assert commands.history.stack.index() == index
    assert navigation.apply(undo, _spec(undo.kind)).error_code == "agent.canvas.preview_expired"


def test_wrong_entry_or_payload_cannot_redirect_review(commands, geometry, navigation):
    _move(commands, geometry)
    undo, _ = _prepare(commands, navigation)
    changed = replace(undo, input_payload={**undo.input_payload, "entry_id": "foreign-step"})
    assert navigation.apply(changed, _spec(changed.kind)).error_code == "agent.canvas.preview_mismatch"
    assert navigation.apply(undo, _spec(undo.kind)).error_code == "agent.canvas.preview_expired"
    assert commands.history.stack.index() == 1
    inspected = _inspect(commands, navigation)
    bad = ActionRequest("canvas.redo", {"history_ref": inspected["history_ref"],
        "expected_revision": inspected["revision"], "entry_id": inspected["undo_entry_id"]}, commands.context)
    assert navigation.preview(bad, _spec(bad.kind)).error_code == "agent.canvas.history_step_unavailable"


def test_quarantined_history_is_readable_but_not_movable(commands, navigation):
    commands.history.quarantine_document("Unknown aggregate state")
    inspected = _inspect(commands, navigation)
    assert inspected["quarantined"]
    assert not inspected["can_undo"] and not inspected["can_redo"]


def test_history_reference_from_previous_turn_cannot_prepare_undo(commands, geometry, navigation):
    _move(commands, geometry)
    first = commands.runtime.create_tool_session(commands.request, commands.context)
    inspected = first.invoke("canvas.inspect_history", {}).payload["output"]
    second = commands.runtime.create_tool_session(replace(commands.request, request_id="another-turn"), commands.context)
    result = second.invoke("canvas.undo", {"history_ref": inspected["history_ref"],
        "expected_revision": inspected["revision"], "entry_id": inspected["undo_entry_id"]})
    assert result.payload["error_code"] == "agent.canvas.history_read_required"
    assert not result.proposed_actions
    assert commands.history.stack.index() == 1


def test_reviewed_history_does_not_undo_focused_native_text(commands, geometry, navigation, qtbot):
    from PySide6.QtWidgets import QLineEdit

    _move(commands, geometry)
    field = QLineEdit()
    qtbot.addWidget(field)
    field.show()
    field.activateWindow()
    field.setFocus()
    qtbot.waitUntil(field.hasFocus)
    field.insert("Native input")
    assert field.isUndoAvailable()
    undo, _ = _prepare(commands, navigation)
    assert navigation.apply(undo, _spec(undo.kind)).status is ActionStatus.APPLIED
    assert field.text() == "Native input" and field.isUndoAvailable()
    field.undo()
    assert field.text() == ""
    assert commands.history.stack.index() == 0


def test_owner_rechecks_context_after_command_preparation(commands, geometry, navigation, monkeypatch):
    _move(commands, geometry)
    undo, _ = _prepare(commands, navigation)
    command = commands.history.stack.command(0)
    prepare = command.prepare_transition

    def changed_context(*args, **kwargs):
        prepare(*args, **kwargs)
        commands.canvas.elements_cache["3"].name = "Manual mutation"

    monkeypatch.setattr(command, "prepare_transition", changed_context)
    before = commands.canvas.elements_cache["2"].geometry_v1.bounds
    result = navigation.apply(undo, _spec(undo.kind))
    assert result.status is ActionStatus.BLOCKED
    assert commands.history.stack.index() == 1
    assert commands.canvas.elements_cache["2"].geometry_v1.bounds == before
    assert command._prepared is None
    assert navigation.apply(undo, _spec(undo.kind)).error_code == "agent.canvas.preview_expired"


def test_successful_undo_with_failed_receipt_stops_task_and_cannot_replay(commands, geometry, navigation, monkeypatch):
    before = commands.canvas.elements_cache["2"].geometry_v1.bounds
    _move(commands, geometry)
    undo, _ = _prepare(commands, navigation)
    capture = commands.service.capture_turn_revision

    def fail_after_move():
        if commands.history.stack.index() == 0:
            assert navigation.history._applying
            raise ElementCommandError("injected_receipt_failure", "Receipt failed after Undo")
        return capture()

    monkeypatch.setattr(commands.service, "capture_turn_revision", fail_after_move)
    result = navigation.apply(undo, _spec(undo.kind))
    assert result.status is ActionStatus.FAILED, result
    assert result.error_code == "agent.canvas.history_outcome_unknown"
    assert result.output_payload["moved"] is True
    assert result.output_payload["owner_status"] == "moved"
    assert result.output_payload["receipt_complete"] is False
    assert result.output_payload["retry_safe"] is False
    assert not result.output_payload["quarantined"]
    assert commands.history.stack.index() == 0 and commands.history.stack.count() == 1
    assert commands.canvas.elements_cache["2"].geometry_v1.bounds == before
    assert not navigation.history._applying
    assert navigation.apply(undo, _spec(undo.kind)).error_code == "agent.canvas.preview_expired"

    task = AgentTaskState()
    task.begin(commands.request, {})
    task.phase = "awaiting_confirmation"
    task.pending_action_ids = {"undo-action"}
    assert not task.decide("undo-action", decision="approved", result=result, retry_blocked=True)
    assert task.phase == "blocked" and not task.pending_action_ids
    assert task.decisions[-1]["status"] == "failed"
    with pytest.raises(ValueError, match="agent.task_not_resumable"):
        task.resume(commands.request)


def test_owner_callback_failure_preserves_failed_status_and_quarantine(commands, navigation):
    model = {"value": 0}
    command = _SetValueCommand(model, before=0, after=1, label="Fail Undo", generation=0,
        behavior=_Behavior(fail_direction=TransitionDirection.UNDO))
    assert commands.history.execute(command).ok
    undo, _ = _prepare(commands, navigation)
    result = navigation.apply(undo, _spec(undo.kind))
    assert result.status is ActionStatus.FAILED, result
    assert result.error_code == "agent.canvas.history_owner_failed"
    assert result.output_payload["owner_status"] == "failed"
    assert result.output_payload["quarantined"] and commands.history.is_quarantined
    assert result.output_payload["moved"] is None
    assert result.output_payload["retry_safe"] is False
    assert model == {"value": 1}  # The owner callback rolled back; quarantine still remains.
    assert navigation.apply(undo, _spec(undo.kind)).error_code == "agent.canvas.preview_expired"


def test_defensive_quarantined_owner_result_is_failed(commands, geometry, navigation, monkeypatch):
    _move(commands, geometry)
    undo, _ = _prepare(commands, navigation)

    def quarantined(*args, **kwargs):
        commands.history.quarantine_document("Owner found uncertain history")
        return ProjectOperationResult(ProjectOperationStatus.QUARANTINED)

    monkeypatch.setattr(commands.history, "reviewed_move", quarantined)
    result = navigation.apply(undo, _spec(undo.kind))
    assert result.status is ActionStatus.FAILED
    assert result.output_payload["owner_status"] == "quarantined"
    assert result.output_payload["quarantined"] and commands.history.is_quarantined
    assert result.output_payload["receipt_complete"] is False
    assert result.output_payload["retry_safe"] is False
    assert commands.history.stack.index() == 1


@pytest.mark.parametrize("error", [RuntimeError("Unknown owner failure"),
                                  ElementCommandError("owner_error", "Unknown owner failure")])
def test_exception_after_entering_owner_is_unknown_failed(commands, geometry, navigation, monkeypatch, error):
    _move(commands, geometry)
    undo, _ = _prepare(commands, navigation)

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(commands.history, "reviewed_move", fail)
    result = navigation.apply(undo, _spec(undo.kind))
    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.canvas.history_outcome_unknown"
    assert result.output_payload["moved"] is None
    assert result.output_payload["retry_safe"] is False
    assert commands.history.stack.index() == 1
    assert not navigation.history._applying
    assert navigation.apply(undo, _spec(undo.kind)).error_code == "agent.canvas.preview_expired"


def test_moved_owner_result_with_wrong_target_quarantines_as_failed(commands, geometry, navigation, monkeypatch):
    _move(commands, geometry)
    undo, _ = _prepare(commands, navigation)
    monkeypatch.setattr(commands.history, "reviewed_move", lambda *args, **kwargs:
        ProjectOperationResult(ProjectOperationStatus.MOVED))
    result = navigation.apply(undo, _spec(undo.kind))
    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.canvas.history_outcome_unknown"
    assert result.output_payload["owner_status"] == "moved"
    assert result.output_payload["postcondition_verified"] is False
    assert result.output_payload["moved"] is None
    assert result.output_payload["quarantined"] and commands.history.is_quarantined
    assert result.output_payload["retry_safe"] is False
    assert navigation.apply(undo, _spec(undo.kind)).error_code == "agent.canvas.preview_expired"


def test_external_client_geometry_then_reviewed_undo_redo(commands, geometry, navigation, tmp_path, qtbot):
    session = ExternalAgentSession(commands.runtime, status_provider=lambda: {"phase": "running"})
    sequence = 0

    def begin_turn():
        nonlocal sequence
        sequence += 1
        session.begin_turn(replace(commands.request, request_id=f"history-{sequence}",
            text="Inspect and prepare one reviewed Canvas operation."), commands.context)

    def call(name, arguments):
        return payload(remote(qtbot, lambda: client.call(name, arguments)))

    def approve():
        proposal = session.service.proposals[0]
        action = ActionRequest(proposal["kind"], proposal["input_payload"], commands.context,
            confirmed=True, request_id=proposal["action_id"], preview_token=proposal["preview_token"])
        result = commands.runtime.apply_action(action)
        assert result.status is ActionStatus.APPLIED, result
        return result

    begin_turn()
    session.open(tmp_path / "external-history")
    try:
        qtbot.waitUntil(lambda: session.bundle is not None, timeout=30000)
        client = ScrephClient(session.bundle.connection_path)
        before = commands.canvas.elements_cache["2"].geometry_v1.bounds
        inspected = call("canvas.inspect_objects", {})["output"]
        moved = call("canvas.move_objects", {"expected_revision": inspected["revision"],
            "targets": [{"object_kind": "element", "id": "2"}], "dx": 5, "dy": 7})
        assert moved["status"] == "preview"
        approve()
        after = commands.canvas.elements_cache["2"].geometry_v1.bounds
        assert after.left == before.left + 5 and after.top == before.top + 7
        for direction, expected in (("undo", before), ("redo", after)):
            begin_turn()
            inspected = call("canvas.inspect_history", {})["output"]
            reviewed = call(f"canvas.{direction}", {"history_ref": inspected["history_ref"],
                "expected_revision": inspected["revision"], "entry_id": inspected[f"{direction}_entry_id"]})
            assert reviewed["status"] == "preview"
            assert commands.canvas.elements_cache["2"].geometry_v1.bounds != expected
            approve()
            assert commands.canvas.elements_cache["2"].geometry_v1.bounds == expected
        assert commands.history.stack.count() == 1 and commands.history.stack.index() == 1
    finally:
        drain(qtbot, session)
