"""Narrow source contracts; live Windows/Monaco acceptance is a separate run."""
from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtTest import QTest

from application_test_lab.journeys.base import LiveJourneyExecution, PrerequisiteUnavailable
from application_test_lab.journeys.code_recovery_execution import CodeWorkspaceRecoveryExecution
from application_test_lab.journeys.code_recovery_fixtures import CASES, CRLF_TEXT, prepare_case
from application_test_lab.journeys.registry import create
from application_test_lab.plans import RunPlan


def test_recovery_journey_is_finitely_registered_with_only_bounded_parameters(tmp_path):
    identity = "code.workspace-recovery"
    plan = RunPlan((identity,)).validated()
    assert plan.parameters[identity] == {"step_delay_ms": 80, "screenshots": True}
    execution = create(identity, SimpleNamespace(workspace_root=tmp_path), plan.parameters[identity], None)
    assert isinstance(execution, CodeWorkspaceRecoveryExecution)
    assert isinstance(execution, LiveJourneyExecution)
    assert execution.journey.__name__ == "code_workspace_recovery"
    assert not execution.prepare_scene
    assert execution.output.is_relative_to(tmp_path)
    with pytest.raises(ValueError, match="Unknown parameters"):
        RunPlan((identity,), {identity: {"invoke": "arbitrary"}}).validated()
    execution.deleteLater()


@pytest.mark.parametrize("case", CASES)
def test_actual_journey_fixtures_have_exact_bytes_and_typed_evidence(tmp_path, case):
    payload, evidence = prepare_case(tmp_path, case)
    change, = payload["workspace_changes"]
    path = Path(evidence["path"])
    assert path.parent == tmp_path
    if case == "crlf-control":
        assert change["change_status"] == "applied"
        assert change["recovery_reason"] == ""
        assert change["before_text"].encode("utf-8") == CRLF_TEXT.encode("utf-8")
        assert path.read_bytes() == b"agent = 2\r\nuser = 0\r\n"
    else:
        assert path.read_bytes() == b"agent = 2\nuser = 1\n"
        assert change["change_status"] == (
            "rollback_conflict" if case == "rollback-conflict" else "history_conflict")
        assert change["recovery_reason"] == "history_discontinuous"
        assert change["recovery_error"] == ""
    if case == "rollback-conflict":
        assert evidence["recovery"]["success"] is False
        assert evidence["recovery"]["restored_paths"] == []
        assert evidence["stages"]["last_tool_write"] == evidence["stages"]["after_rollback"]
    assert json.loads(json.dumps(evidence)) == evidence


@pytest.mark.parametrize("termination", ["success", "failure", "cancel"])
@pytest.mark.parametrize("initial", [None, b'{"original": true}\r\n'])
def test_recovery_cleanup_closes_owned_window_before_local_state_restore(
    qt_application, tmp_path, monkeypatch, termination, initial
):
    state = tmp_path / "codegen_ui.json"
    if initial is not None:
        state.write_bytes(initial)
    context = SimpleNamespace(workspace_root=tmp_path, session_tainted=False)
    execution = CodeWorkspaceRecoveryExecution(context, parameters={"screenshots": False})
    execution.output.mkdir(parents=True)
    execution.capture_local_state(state)
    completed = []

    class WindowLifecycleProbe(QObject):
        # QObject lifetime only: no alternative Code GUI or rendered mock backend.
        def close(self):
            state.write_bytes(b"state written during normal window shutdown")
            self.deleteLater()

        def grab(self):
            raise RuntimeError("No window screenshot in this lifecycle unit test")

    window = WindowLifecycleProbe()
    execution.own_window(window)

    def finish_base(owner, error="", details="", *, blocked=False):
        owner.cleanup.close()
        owner.done = True
        completed.append((error, blocked))

    monkeypatch.setattr(LiveJourneyExecution, "_finish", finish_base)
    if termination == "cancel":
        execution.cancel()
    else:
        execution._finish("injected scenario failure" if termination == "failure" else "")
    assert not execution.done  # Wait for owned QObject's deferred destruction first.
    for _ in range(80):
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QTest.qWait(5)
        if execution.done:
            break
    assert execution.done
    assert (state.read_bytes() if state.exists() else None) == initial
    result = json.loads((execution.output / "recovery-evidence.json").read_text("utf-8"))
    assert result["local_state"]["restored"]
    assert result["owned_window_destroyed"]
    assert bool(completed[0][0]) == (termination != "success")
    assert not context.session_tainted
    execution.deleteLater()


def test_recovery_journey_blocks_offscreen_instead_of_simulating_monaco(qt_application, monkeypatch, tmp_path):
    from application_test_lab.journeys import code_workspace_recovery as module
    monkeypatch.setattr(
        module, "QApplication", SimpleNamespace(platformName=lambda: "offscreen")
    )
    execution = CodeWorkspaceRecoveryExecution(
        SimpleNamespace(workspace_root=tmp_path), parameters={"screenshots": False}
    )
    with pytest.raises(PrerequisiteUnavailable, match="platform windows"):
        next(execution.journey(execution))
    assert execution.owned_window is None
    assert not execution.output.exists()
    execution.deleteLater()


def test_journey_has_explicit_presentation_boundary_and_visible_undo_route():
    from application_test_lab.journeys import code_workspace_recovery as journey
    source = Path(journey.__file__).read_text("utf-8")
    tree = ast.parse(source)
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    assert any(isinstance(node.func, ast.Attribute) and node.func.attr == "present"
               and ast.unparse(node.func.value) == "widget._workspace_change_presenter" for node in calls)
    # Prevent this acceptance journey regressing to hidden command calls/list injection.
    prohibited = {"_undo_last_edit", "_restore_history_entry", "replace_entries",
                  "setCurrentRow", "_show_edit_history"}
    assert not any(isinstance(node.func, ast.Attribute) and node.func.attr in prohibited for node in calls)
    assert "model_dispatch" in source and '"not_requested"' in source
    assert "codegenEditHistoryList" in source


def test_history_inspection_helper_uses_real_dialog_before_lab_guard(qt_application, tmp_path):
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QWidget, QMenu
    from application_test_lab.dialog_guard import LiveDialogGuard
    from application_test_lab.journeys.code_workspace_recovery import _inspect_history
    from ide_interaction.codegen.gui.dialogs import show_edit_history_dialog
    from ide_interaction.codegen.gui.edit_history import EditHistory
    from ide_interaction.codegen.gui.workspace_change_presenter import CodegenWorkspaceChangePresenter

    payload, _ = prepare_case(tmp_path, "crlf-control")
    history = EditHistory()
    CodegenWorkspaceChangePresenter(
        translate=lambda text: text, add_change_entry=lambda **kwargs: None,
        record_edit=history.record_edit, save_state=lambda: None,
        append_chat=lambda *_args: None,
    ).present(payload)
    window = QWidget()
    menu = QMenu(window)
    action = menu.addAction("History")
    action.triggered.connect(lambda: show_edit_history_dialog(window, history.entries))
    guard = LiveDialogGuard(tmp_path / "dialogs")
    guard.start()
    try:
        window.show()
        menu.popup(window.mapToGlobal(QPoint(10, 10)))
        QTest.qWait(10)
        execution = SimpleNamespace(parameters={"screenshots": False}, output=tmp_path, final_evidence={})
        evidence = _inspect_history(execution, window, menu, action)
        assert evidence["row_count"] == 1
        assert "crlf-control.py" in evidence["row_text"]
        assert evidence["screenshot"] is None  # No pictures from a substitute GUI harness.
        guard.inspect()
        assert guard.failures_since(0) == []
        assert history.can_undo()  # Inspect/close is not Undo.
    finally:
        guard.close()
        menu.close()
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
