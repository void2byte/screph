from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from PySide6.QtCore import Qt, QRectF
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QVBoxLayout, QWidget

from screen_selector.cv.practice.card import PracticeCard
from screen_selector.cv.practice.presentation import TargetHighlight
from screen_selector.cv.practice.state import Observation, PracticeState
from screen_selector.cv.panel.result_observation import CVResultReceipt, current_result_receipt, input_matches_current


def receipt(**kwargs):
    values = dict(job_id="run-1", owner_id="panel", context_key="roi-1", input_json="{}",
                  method_id="Edges", ui_mode="single_method", params_json='{"threshold1":50,"threshold2":150}',
                  parameter_revision=1, recipe_hash="recipe-1", mask_digest="mask-1", edge_pixels=50, pixels=1000)
    return CVResultReceipt(**(values | kwargs))


def observation(result=None, **kwargs):
    return Observation(**(dict(source_key=("project", "camera", 1), context_key="roi-1",
                              roi_ready=True, method_ready=True, result=result) | kwargs))


def test_undo_parameter_edit_and_reopen_recompute_conditions():
    state = PracticeState()
    original = observation(receipt())
    assert state.evaluate(original) == "compare"
    assert state.evaluate(replace(original, result=None)) == "calculate"
    changed = observation(receipt(job_id="run-2", params_json='{"threshold1":20,"threshold2":80}',
                                  mask_digest="mask-2"))
    assert state.evaluate(changed) == "review"
    assert state.review(changed)
    assert state.evaluate(changed) == "complete"
    state.bind(changed)  # Reopening reads current data, never a saved step number.
    assert state.evaluate(changed) == "compare"
    seen = state.seen.copy()
    assert state.evaluate(observation(roi_ready=False, context_key="no-roi")) == "roi"
    assert not state.satisfied_now["calculate"]
    assert state.seen.issuperset(seen)
    assert state.baseline is None


def test_different_parameters_with_identical_output_do_not_satisfy_comparison():
    state = PracticeState()
    state.evaluate(observation(receipt()))
    assert state.evaluate(observation(receipt(job_id="run-2", params_json='{"threshold1":49,"threshold2":150}'))) == "compare"
    assert not state.satisfied_now["compare"]


def test_upstream_material_change_starts_a_new_comparison():
    state = PracticeState()
    state.evaluate(observation(receipt(input_json='{"material_revision":1}')))
    new = receipt(job_id="run-2", params_json='{"threshold1":20,"threshold2":80}',
                  mask_digest="mask-2", input_json='{"material_revision":2}')
    assert state.evaluate(observation(new)) == "compare"
    assert state.baseline is new
    assert not state.satisfied_now["compare"]


def test_unavailable_method_does_not_offer_a_broken_exercise():
    state = PracticeState()
    assert state.evaluate(observation(method_available=False)) == "unavailable"
    assert not any(state.satisfied_now.values())


def test_foreign_source_needs_rebinding_and_transfer_is_not_inferred():
    state = PracticeState()
    state.evaluate(observation(receipt()))
    other = observation(receipt(), source_key=("another-project", "coffee", 2))
    assert state.evaluate(other) == "changed"
    assert not state.satisfied_now["calculate"]
    state.bind(other)
    state.evaluate(other)
    changed = replace(other, result=receipt(job_id="run-2", params_json='{"threshold1":20,"threshold2":80}', mask_digest="mask-2"))
    assert state.review(changed)
    assert state.start_independent(changed)
    assert state.evaluate(changed) == "independent"
    assert not state.finish_independent(changed)
    transfer = replace(changed, source_key=("another-project", "clock", 3))
    assert not state.finish_independent(transfer)  # A different label cannot relabel an old run.
    transfer = replace(transfer, context_key="roi-2", result=receipt(job_id="run-3", context_key="roi-2"))
    assert state.finish_independent(transfer)
    assert state.last_attempt["assessment"] == "self_report"
    assert not state.transferred and not state.last_attempt["transferred"]


def test_current_receipt_rejects_edited_parameters_and_material(monkeypatch):
    from screen_selector.cv.panel import result_observation as owner
    monkeypatch.setattr(owner, "get_current_algo_mode_key", lambda _: "Edges")
    monkeypatch.setattr(owner, "get_current_algo_ui_mode", lambda _: "single_method")
    accepted = receipt(input_json='{"material_revision":2}')
    token = SimpleNamespace(to_dict=lambda: {"material_revision": 2})
    panel = SimpleNamespace(
        _accepted_apply_receipt=accepted, execution_context=SimpleNamespace(owner_id="panel"),
        _last_execution_recipe_hash="recipe-1", automatic_compute=SimpleNamespace(revision=1),
        current_selection_context_token=lambda: SimpleNamespace(stable_key="roi-1"),
        method_params_editor=SimpleNamespace(get_params=lambda: json.loads(accepted.params_json)),
        roi_source_router=SimpleNamespace(descriptor=SimpleNamespace(available=True, token=token)),
    )
    assert current_result_receipt(panel) is accepted
    panel.automatic_compute.revision = 2
    assert current_result_receipt(panel) is None
    panel.automatic_compute.revision = 1
    token.to_dict = lambda: {"material_revision": 3}
    assert not input_matches_current(panel, {"material_revision": 2})
    assert current_result_receipt(panel) is None


def test_independent_card_hides_teaching_and_escape_is_local(qtbot):
    card = PracticeCard(None)
    qtbot.addWidget(card)
    card.resize(420, 500)
    card.show()
    qtbot.waitExposed(card)
    card.activateWindow()
    qtbot.waitUntil(card.isActiveWindow)
    card.render("roi")
    card.gesture.play(reduced_motion=True)
    card.explanation.show()
    card.render("independent", has_comparison=True)
    assert card.gesture.isHidden() and card.explanation.isHidden() and card.comparison.isHidden()
    assert card.buttons["where"].isHidden() and card.buttons["why"].isHidden()
    assert not card.buttons["finish"].isEnabled()
    card.boundary.setChecked(True)
    card.noise.setChecked(True)
    assert card.buttons["finish"].isEnabled()
    card.buttons["close"].setFocus()
    qtbot.waitUntil(lambda: card.buttons["close"].hasFocus())
    QApplication.processEvents()
    with qtbot.waitSignal(card.action) as event:
        qtbot.keyClick(card.buttons["close"], Qt.Key.Key_Escape)
    assert event.args == ["close"]


def test_owner_rejects_completed_job_after_upstream_material_change():
    from runtime.qt_jobs import JobResult, JobStatus
    from screen_selector.cv.async_ops.processing import CVApplyWorkerResult
    from screen_selector.cv.methods.core.types import CVFrame
    from screen_selector.cv.panel.apply_handler import _handle_apply_job_result
    from test_cv_apply_jobs import _request

    request = replace(_request(), input_token_json='{"material_revision":2}')
    panel = SimpleNamespace(roi_source_router=SimpleNamespace(descriptor=SimpleNamespace(
        available=True, token=SimpleNamespace(to_dict=lambda: {"material_revision": 3}))))
    result = JobResult(request=SimpleNamespace(job_id="late"), status=JobStatus.SUCCEEDED,
                       value=CVApplyWorkerResult(request, CVFrame()))
    publication = _handle_apply_job_result(panel, result, request)
    assert not publication.accepted and publication.reason == "input_material_changed"
    assert not hasattr(panel, "_last_execution_recipe_hash")


@pytest.mark.parametrize("method", ["Hough-Circles", "Seg-GrabCut"])
def test_mask_publication_has_a_receipt_but_stale_parameters_invalidate_it(monkeypatch, method):
    import hashlib
    import numpy as np
    from runtime.qt_jobs import JobResult, JobStatus
    from screen_selector.cv.async_ops.processing import CVApplyWorkerResult
    from screen_selector.cv.methods.core.types import CVFrame
    from screen_selector.cv.panel import result_observation as owner
    from test_cv_apply_jobs import _request

    request = replace(_request(), mode=method, ui_mode="single_method")
    mask = np.array([[0, 255], [255, 0]], dtype=np.uint8)
    result = JobResult(request=SimpleNamespace(job_id="hough-job"), status=JobStatus.SUCCEEDED,
                       value=CVApplyWorkerResult(request, CVFrame(mask=mask)))
    panel = SimpleNamespace(
        execution_context=SimpleNamespace(owner_id=request.owner_id),
        current_selection_context_token=lambda: SimpleNamespace(stable_key=request.context_revision),
        _last_execution_recipe_hash=request.execution_recipe_hash,
        automatic_compute=SimpleNamespace(revision=request.automatic_revision),
        method_params_editor=SimpleNamespace(get_params=lambda: json.loads(request.params_json)),
    )
    monkeypatch.setattr(owner, "get_current_algo_mode_key", lambda _: method)
    monkeypatch.setattr(owner, "get_current_algo_ui_mode", lambda _: "single_method")
    owner.remember_accepted_result(panel, request, result)
    receipt = owner.current_result_receipt(panel)
    assert receipt is not None
    assert receipt.job_id == "hough-job"
    assert receipt.mask_digest == hashlib.sha256(mask.tobytes()).hexdigest()
    panel.automatic_compute.revision += 1
    assert owner.current_result_receipt(panel) is None
    owner.remember_accepted_result(panel, replace(request, ui_mode="pipeline"), result)
    assert panel._accepted_apply_receipt is None


def test_highlight_resolves_recreated_control_and_cleans_up(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    layout = QVBoxLayout(window)
    target = QLineEdit(window)
    layout.addWidget(target)
    window.show()
    highlight = TargetHighlight(window)
    highlight.show(lambda: target)
    assert highlight.band is not None
    old = target
    target = QLineEdit(window)
    layout.replaceWidget(old, target)
    old.hide()
    old.deleteLater()
    target.show()
    qtbot.waitUntil(lambda: target.isVisible())
    highlight.refresh()
    assert highlight.band.frame_rect == QRectF(target.geometry())
    assert highlight.band.geometry() == window.rect()
    highlight.clear()
    assert highlight.band is None and not highlight.timer.isActive()


def test_flow_buttons_grow_after_locale_and_style_change(qtbot):
    from screen_selector.cv.widgets.flow_layout import FlowLayout
    window = QWidget()
    qtbot.addWidget(window)
    layout = FlowLayout(window)
    buttons = [QPushButton("短", window) for _ in range(4)]
    for button in buttons:
        layout.addWidget(button)
    window.resize(460, 160)
    window.show()
    qtbot.waitUntil(lambda: buttons[0].isVisible())
    for button in buttons:
        button.setText("Проверил результат обработки")
    window.setStyleSheet("QPushButton { padding: 6px 12px; }")
    qtbot.waitUntil(lambda: all(button.width() >= button.minimumSizeHint().width() for button in buttons))
    assert buttons[2].y() > buttons[0].y()
