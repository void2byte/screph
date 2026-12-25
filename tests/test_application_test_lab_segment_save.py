"""Source/registration contracts; Windows screenshots are qualified by the local operator."""
import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from application_test_lab.journeys.base import LiveJourneyExecution, PrerequisiteUnavailable
from application_test_lab.journeys.registry import create
from application_test_lab.plans import RunPlan


def test_segment_save_is_finite_bounded_no_model_journey(tmp_path):
    plan = RunPlan(("cv.segment-save",)).validated()
    assert plan.parameters["cv.segment-save"] == {"step_delay_ms": 80, "screenshots": True}
    execution = create("cv.segment-save", SimpleNamespace(workspace_root=tmp_path), plan.parameters["cv.segment-save"], None)
    assert isinstance(execution, LiveJourneyExecution)
    assert execution.journey.__name__ == "segment_save"
    assert execution.prepare_scene and not execution.retain_project
    with pytest.raises(ValueError, match="Unknown parameters"):
        RunPlan(("cv.segment-save",), {"cv.segment-save": {"invoke": "anything"}}).validated()
    execution.deleteLater()


def test_segment_save_does_not_present_offscreen_as_visual_acceptance(monkeypatch):
    from application_test_lab.journeys import segment_save as module
    monkeypatch.setattr(
        module, "QApplication", SimpleNamespace(platformName=lambda: "offscreen")
    )
    with pytest.raises(PrerequisiteUnavailable, match="platform windows"):
        next(module.segment_save(SimpleNamespace()))


def test_segment_save_uses_visible_actions_and_scoped_fault():
    from application_test_lab.journeys import segment_save
    tree = ast.parse(Path(segment_save.__file__).read_text("utf-8"))
    source = ast.unparse(tree)
    assert "_click(panel.save_segments_btn)" in source
    assert "_click(dialog.retry_button)" in source
    # The fault may not survive yield/cancel or a failed synchronous Save.
    scopes = [node for node in ast.walk(tree) if isinstance(node, ast.Try)
              and any(isinstance(item, ast.Assign) and any(
                  ast.unparse(target) == "cv_saver.append_image_to_element_series" for target in item.targets)
                      for item in node.body)]
    assert len(scopes) == 1 and scopes[0].finalbody
    assert not any(isinstance(node, (ast.Yield, ast.YieldFrom)) for item in scopes[0].body for node in ast.walk(item))
    assert "cv_saver.append_image_to_element_series = original" in ast.unparse(scopes[0].finalbody[0])
    calls = {ast.unparse(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
    assert not {"eval", "exec", "get_backend", "preload_model"}.intersection(calls)


def test_capture_checks_real_feedback_geometry(panel, qtbot):
    from test_cv_segment_save_receipts import save
    from screen_selector.cv.results.segment_feedback import present_segment_receipts
    from application_test_lab.journeys.segment_save import _capture
    receipt = save(panel)
    panel.show()
    dialog = present_segment_receipts(panel, (receipt,))
    qtbot.waitUntil(lambda: dialog.isVisible() and dialog.summary.height() >= dialog.summary.heightForWidth(dialog.summary.width()))
    data = _capture(SimpleNamespace(parameters={"screenshots": False}), dialog, "component")
    assert data["geometry"]["summary_fully_visible"]
    assert data["geometry"]["horizontal_scroll"] == 0
    assert not data["retry_enabled"] and receipt.image_path in data["details"]
    assert "screenshot" not in data
    dialog.close()


# Reuse the actual writer/canonical gateway fixture instead of another GUI shell.
from test_cv_segment_save_receipts import panel


@pytest.mark.parametrize("fail_during_scope", [False, True])
def test_journey_segment_mode_uses_real_combo_and_restores_on_exit(qtbot, fail_during_scope):
    from contextlib import ExitStack
    from PySide6.QtWidgets import QComboBox, QWidget
    from screen_selector.cv.panel.constants import (
        MODE_KEY_ROLE, get_current_segment_mode_key, populate_segment_mode_box,
    )
    from application_test_lab.journeys.segment_save import (
        _preserve_segment_mode, _select_segment_mode,
    )

    panel = QWidget()
    qtbot.addWidget(panel)
    panel.save_segments_mode_box = QComboBox(panel)
    combo = panel.save_segments_mode_box
    populate_segment_mode_box(panel, combo, selected_mode_key="bbox")
    # Real production population exposes the original mismatch; no fake role data.
    assert combo.findData("mask_all") >= 0
    assert combo.findData("mask_all", MODE_KEY_ROLE) == -1
    evidence = {}
    try:
        with ExitStack() as cleanup:
            ex = SimpleNamespace(panel=panel, defer=cleanup.callback, final_evidence=evidence)
            assert _preserve_segment_mode(ex) == "bbox"
            _select_segment_mode(panel, "mask_all")
            assert get_current_segment_mode_key(panel) == "mask_all"
            # Production retranslation repopulates the combo. Restore by key, not index/text.
            populate_segment_mode_box(panel, combo, selected_mode_key="mask_all")
            if fail_during_scope:
                raise RuntimeError("injected scenario failure/cancel")
    except RuntimeError as exc:
        assert fail_during_scope and str(exc) == "injected scenario failure/cancel"
    assert get_current_segment_mode_key(panel) == "bbox"
    assert evidence["segment_mode_restored"] is True


@pytest.fixture
def observed_segment_step(panel, qtbot, tmp_path):
    """Real diagnostics/cancel route, GUI click, writer and gateway; no app bootstrap."""
    from PySide6.QtWidgets import QComboBox, QPushButton, QVBoxLayout
    from application_test_lab.diagnostics import RuntimeDiagnostics
    from application_test_lab.runner import ScenarioPlanRunner
    from screen_selector.cv.panel.constants import populate_segment_mode_box
    from screen_selector.cv.results import segment_saver
    from shiboken6 import isValid

    panel.save_segments_mode_box = QComboBox(panel)
    populate_segment_mode_box(panel, panel.save_segments_mode_box, "mask_all")
    panel.save_segments_btn = QPushButton("Save", panel)
    panel.save_segments_btn.clicked.connect(lambda: segment_saver.save_segments_to_results(panel))
    layout = QVBoxLayout(panel)
    layout.addWidget(panel.save_segments_mode_box)
    layout.addWidget(panel.save_segments_btn)
    panel.show()
    qtbot.waitUntil(lambda: not panel.save_segments_btn.visibleRegion().isEmpty())
    diagnostics = RuntimeDiagnostics(panel)
    context = SimpleNamespace(workspace_root=tmp_path, diagnostics=diagnostics, session_tainted=False)
    ex = LiveJourneyExecution(context, scenario_id="cv.segment-save",
                             parameters={"step_delay_ms": 80, "screenshots": False},
                             journey=None, parent=panel, prepare=False)
    ex.panel = ex.selector = panel
    ex.canvas = panel.mw.canvas_controller
    ex.output.mkdir(parents=True)
    events = []

    def cleanup():
        events.append("cleanup")
        dialog = getattr(panel, "_segment_save_feedback", None)
        if dialog is not None and isValid(dialog):
            dialog.close()

    ex.defer(cleanup)
    runner = ScenarioPlanRunner(context, RunPlan(("cv.segment-save",)), parent=panel)
    # Exercise its real background-fault slot without starting another application.
    runner._active = ex
    diagnostics.start()
    try:
        yield SimpleNamespace(ex=ex, panel=panel, diagnostics=diagnostics, events=events)
    finally:
        if not ex.done:
            ex.cancel()
        diagnostics.close()
        runner._active = None
        diagnostics.fault.disconnect(runner._on_background_fault)


@pytest.mark.parametrize("registered", [False, True])
def test_attachment_diagnostic_and_receipt_write_precede_cleanup(
        observed_segment_step, monkeypatch, qtbot, registered):
    from application_test_lab.journeys.segment_save import _click, _save_with_expected_attachment_fault
    from project_core.storage import ArtifactStore
    from screen_selector.cv.results import cv_saver
    from screen_selector.cv.results.segment_receipt import AttachmentStatus
    from test_cv_segment_save_receipts import artifacts, fail

    case = observed_segment_step
    ex, panel, diagnostics = case.ex, case.panel, case.diagnostics
    original = ArtifactStore.replace_json
    write_states = []

    def observe_replace(store, artifact_ref, value, **kwargs):
        if artifact_ref.startswith("segment_receipts/"):
            write_states.append((ex.advancing, ex.done, ex.cancel_requested, list(case.events)))
            case.events.append("publication-enter")
            result = original(store, artifact_ref, value, **kwargs)
            case.events.append("publication-exit")
            return result
        return original(store, artifact_ref, value, **kwargs)

    monkeypatch.setattr(ArtifactStore, "replace_json", observe_replace)
    if not registered:
        monkeypatch.setattr(cv_saver, "append_image_to_element_series", fail)

    def step():
        if registered:
            _save_with_expected_attachment_fault(ex)
        else:
            _click(panel.save_segments_btn)
        case.events.append("save-return")
        yield None

    ex.flow = step()
    ex._advance()
    receipt, = panel.last_segment_save_receipts
    assert receipt.attachment_status == AttachmentStatus.FAILED
    assert not receipt.receipt_error
    assert ArtifactStore(receipt.target.artifact_root).load_json(receipt.receipt_ref)["attachment_status"] == "failed"
    assert write_states == [(True, False, not registered, [])]
    assert diagnostics.records[0]["expected"] is registered
    assert len(diagnostics.records) == 1
    assert not diagnostics.expectations._items
    assert case.events[:3] == ["publication-enter", "publication-exit", "save-return"]
    if not registered:
        assert ex.cancel_requested and ex.done
        assert case.events[3:] == ["cleanup"]
        return

    assert not ex.cancel_requested and not ex.done and "cleanup" not in case.events
    expected, = ex.final_evidence["injected_attachment_failure"]
    assert expected["operation_id"] == receipt.operation_id
    assert expected["observed"] == 1 and expected["scope_closed"]
    dialog = panel._segment_save_feedback
    qtbot.waitUntil(lambda: dialog.isVisible() and not dialog.retry_button.visibleRegion().isEmpty())
    assert dialog.retry_button.isEnabled() and receipt.image_path in dialog.details.toPlainText()
    before = artifacts(receipt)
    _click(dialog.retry_button)
    retried, = dialog.receipts
    assert retried.complete and retried.operation_id == receipt.operation_id
    assert artifacts(retried) == before
    assert len(panel.mw.canvas_controller.elements_cache["1"].image_series) == 1
    assert panel.mw.project_undo_service.stack.count() == 1
    assert not diagnostics.failures_since(0) and not ex.cancel_requested and not ex.done
    assert "cleanup" not in case.events and not dialog.retry_button.isEnabled()
    ex.cancel()
    assert ex.done and case.events[-1] == "cleanup"


@pytest.mark.parametrize("unexpected", ["other_receipt", "duplicate", "receipt_storage"])
def test_fault_expectation_does_not_hide_other_or_excess_errors(
        observed_segment_step, monkeypatch, unexpected):
    from application_test_lab.journeys.segment_save import _save_with_expected_attachment_fault
    from screen_selector.cv.results import cv_saver, segment_saver
    from screen_selector.cv.results.segment_attachment import logger

    case = observed_segment_step
    ex, diagnostics = case.ex, case.diagnostics
    original_retry = segment_saver.retry_segment_attachment
    original_append = cv_saver.append_image_to_element_series

    def retry_with_extra_error(owner, receipt):
        result = original_retry(owner, receipt)
        if unexpected == "receipt_storage":
            message = "Cannot persist segment save receipt " + receipt.operation_id
        else:
            identity = "another-receipt" if unexpected == "other_receipt" else receipt.operation_id
            message = "Segment attachment failed; saved bundle retained: " + identity
        try:
            raise RuntimeError("additional test diagnostic, not the attachment fixture")
        except RuntimeError:
            logger.exception(message)
        # The real fault consumer requested cancel; cleanup cannot run inside this stack.
        assert ex.cancel_requested and ex.advancing and not ex.done and not case.events
        return result

    monkeypatch.setattr(segment_saver, "retry_segment_attachment", retry_with_extra_error)

    def step():
        _save_with_expected_attachment_fault(ex)
        case.events.append("save-return")
        yield None

    ex.flow = step()
    ex._advance()
    assert [item["expected"] for item in diagnostics.records] == [True, False]
    assert len(diagnostics.failures_since(0)) == 1
    assert ex.cancel_requested and ex.done and case.events == ["save-return", "cleanup"]
    assert not diagnostics.expectations._items
    assert cv_saver.append_image_to_element_series is original_append
    assert segment_saver.retry_segment_attachment is retry_with_extra_error


def test_fault_scope_restores_ports_when_visible_save_is_unavailable(observed_segment_step):
    from application_test_lab.journeys.segment_save import _save_with_expected_attachment_fault
    from screen_selector.cv.results import cv_saver, segment_saver

    case = observed_segment_step
    original_retry = segment_saver.retry_segment_attachment
    original_append = cv_saver.append_image_to_element_series
    case.panel.save_segments_btn.setEnabled(False)
    with pytest.raises(AssertionError, match="not visible/enabled"):
        _save_with_expected_attachment_fault(case.ex)
    assert segment_saver.retry_segment_attachment is original_retry
    assert cv_saver.append_image_to_element_series is original_append
    assert not case.diagnostics.expectations._items and not case.diagnostics.records
