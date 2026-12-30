from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from schemas.project_validation import canonical_project_schema_validator

from screen_selector.selector.application.authoring.cv_state import (
    CanvasCVLifecycle, CanvasCVState, CanvasCVStateStore, ComputeBasis, PROPERTY_KEY as RESULT_KEY,
    action_label, compute_basis, read_saved_processing, result_receipt, saved_state,
)
from screen_selector.selector.application.deferred_cv_binding import (
    DeferredCVBindingController,
)
from screen_selector.cv.candidate_to_markup import mark_canvas_cv_result_applied
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.persistence.serializers import (
    screen_element_from_dict,
    screen_element_to_dict,
)
from test_cv_automatic_compute import AutoPanel, assign_current_test_workflow
from PySide6.QtGui import QColor, QImage
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QWidget
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.ui.canvas.controller import (CanvasController)
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
from screen_selector.cv.deferred_binding import PROPERTY_KEY, binding_recipe_hash


def _receipt_provenance(
    context, *, source_revision="test-source", artifact_sha256="sha256:" + "f" * 64
):
    return {
        "canonical_source_sha256": artifact_sha256,
        "selection_context": context.to_dict(),
        "selection_geometry": {"source": {"revision": source_revision}},
    }


BINDING = {
    "format": "screph.cv-compute-binding.v2", "mode": "Edges", "ui_mode": "single_method", "cv_mode": "general",
    "params": {"threshold": 7}, "pipeline": {}, "graph": {}, "full_image": False,
}


def _bound(**properties):
    return ScreenElement(id="one", x1=0, y1=0, x2=32, y2=32, properties={
        PROPERTY_KEY: json.loads(json.dumps(BINDING)), "geometry_source_sha256": "a" * 64, **properties})


def _saved(element, **changes):
    basis = compute_basis(element, BINDING)
    return result_receipt(basis, run_id="run-1", artifact_ref="cv/run-1/output.png", **changes)


def test_action_labels_follow_the_state():
    basis = ComputeBasis("recipe", 0, "")
    def label(state, saved=False):
        return action_label(CanvasCVState("one", basis, state, result_saved=saved))
    texts = {"compute": "Calculate CV", "save": "Save CV result", "recompute": "Recompute CV", "retry": "Retry CV"}
    texts = {key: QCoreApplication.translate("CanvasCVLifecycle", text) for key, text in texts.items()}
    assert label(CanvasCVLifecycle.ASSIGNED) == label(CanvasCVLifecycle.STALE, True) == texts["compute"]
    assert label(CanvasCVLifecycle.READY) == texts["save"]
    assert label(CanvasCVLifecycle.READY, True) == texts["recompute"]
    assert label(CanvasCVLifecycle.ERROR) == texts["retry"]


@pytest.mark.parametrize("change", ["", "recipe_changed", "geometry_changed", "source_identity_changed"])
def test_a_saved_result_is_current_while_what_it_was_computed_from_is(change):
    element = _bound()
    assert saved_state(element).state is CanvasCVLifecycle.ASSIGNED
    element.properties[RESULT_KEY] = _saved(element)
    if change == "recipe_changed":
        element.properties[PROPERTY_KEY]["params"]["threshold"] = 8
    elif change == "geometry_changed":
        element.geometry_revision += 1
    elif change:
        element.properties["geometry_source_sha256"] = "b" * 64
    state = saved_state(element)
    assert (state.state, state.message) == (
        (CanvasCVLifecycle.STALE, change) if change else (CanvasCVLifecycle.READY, ""))
    assert state.result["run_id"] == "run-1"
    for name in ("result", "binding"):
        schema = json.loads(next((Path(__file__).parents[1] / "schemas").glob(
            f"screph-cv-compute-{name}-{2 if name == 'binding' else 1}.0.0.schema.json")).read_text(encoding="utf-8"))
        Draft202012Validator(schema).validate(element.properties[f"cv_compute_{name}"])
        canonical_project_schema_validator().evolve(schema={"$ref": schema["$id"]}).validate(
            element.properties[f"cv_compute_{name}"])


def _version_1(state="ready", *, result=True, presentation="", geometry_revision=0):
    """An element as an earlier Screph saved it."""
    binding = {**BINDING, "format": "screph.cv-compute-binding.v1", "source_ref": "canvas-a.png",
               "source_sha256": "sha256:" + "a" * 64, "presentation_id": presentation, "presentation_recipe_hash": ""}
    lifecycle = {
        "format": "screph.cv-compute-lifecycle.v1", "state": state, "result_saved": result, "result_applied": True,
        "message": "", "result": {"run_id": "run-1", "artifact_ref": "", "artifact_sha256": ""} if result else None,
        "intent": {"binding_recipe_hash": binding_recipe_hash(binding), "source_identity": "sha256:" + "a" * 64,
                   "selection_context": {"element_id": "one", "geometry_revision": geometry_revision}}}
    return _bound(cv_compute_binding=binding, cv_compute_lifecycle=lifecycle)


@pytest.mark.parametrize("saved,expected", [
    (_version_1(), CanvasCVLifecycle.READY),
    (_version_1(geometry_revision=3), CanvasCVLifecycle.STALE),
    (_version_1("stale"), CanvasCVLifecycle.STALE),
    (_version_1(presentation="edges"), CanvasCVLifecycle.STALE),
    (_version_1("stale", result=False), CanvasCVLifecycle.ASSIGNED),
])
def test_processing_of_an_earlier_version_keeps_its_recipe_and_its_saved_result(saved, expected):
    loaded = screen_element_from_dict(screen_element_to_dict(saved))
    assert loaded.properties[PROPERTY_KEY] == BINDING
    assert "cv_compute_lifecycle" not in loaded.properties
    state = saved_state(loaded)
    assert state.state is expected
    assert (RESULT_KEY in loaded.properties) == (expected is not CanvasCVLifecycle.ASSIGNED)
    if state.result_saved:
        assert state.result["run_id"] == "run-1" and state.result_applied
    assert read_saved_processing(loaded.properties) is loaded.properties


def test_cheap_automatic_compute_runs_an_explicitly_assigned_binding(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch, mode="Edges")
    elements = {"one": ScreenElement(id="one", x1=0, y1=0, x2=32, y2=32)}
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(get_element_by_id=elements.get),
        canvas_controller=SimpleNamespace(
            update_element=lambda value: elements.update({value.id: value})
        ),
    )
    controller = DeferredCVBindingController(owner, panel)
    assign_current_test_workflow(panel, controller)
    panel.apply(force_save=False, automatic=True)
    assert controller.has_binding("one")
    assert controller.state_for("one").state is CanvasCVLifecycle.RUNNING


def test_fresh_preview_of_a_reopened_binding_uses_the_current_selection_without_saving(qtbot, monkeypatch):
    from copy import deepcopy

    panel = AutoPanel(qtbot, monkeypatch)
    elements = {"one": ScreenElement(id="one", x1=0, y1=0, x2=32, y2=32)}
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(get_element_by_id=elements.get),
        canvas_controller=SimpleNamespace(update_element=lambda value: elements.update({value.id: value})),
    )
    controller = DeferredCVBindingController(owner, panel)
    previous = assign_current_test_workflow(panel, controller)
    elements["one"].geometry_revision = 1
    elements["one"].properties[RESULT_KEY] = {
        **_saved(elements["one"]), "recipe_hash": "an earlier recipe"}
    saved = deepcopy(elements["one"].properties)
    panel.context = replace(panel.context, project_ref="copy.json", source_revision=2)
    controller.cv_states = CanvasCVStateStore()
    assert controller.state_for("one").state is CanvasCVLifecycle.STALE
    unrelated = replace(previous, context_revision=panel.context.stable_key, params_json='{"threshold": 17}')
    controller._on_submitted(unrelated)
    controller._on_completed(unrelated, "ready", False)
    assert controller.state_for("one").state is CanvasCVLifecycle.STALE
    panel.apply(force_save=False, explicit_run=True)
    fresh = panel.submitted[-1]
    assert controller.state_for("one").state is CanvasCVLifecycle.RUNNING
    controller._on_completed(previous, "error", False)
    assert controller.state_for("one").state is CanvasCVLifecycle.RUNNING
    controller._on_completed(fresh, "ready", False)
    current = controller.state_for("one")
    assert current.state is CanvasCVLifecycle.READY and not current.result_saved
    assert current.context_key == panel.context.stable_key
    assert current.action_key == "save"
    assert elements["one"].properties == saved

    # A click must use the live result even if the last history entry predates this run.
    from screen_selector.cv.results import cv_saver
    panel._last_result_frame = SimpleNamespace(preview_qimg=QImage(2, 2, QImage.Format.Format_RGB32))
    panel.prepare_context_sensitive_operation = Mock()
    owner.selection_coordinator = Mock()
    writer = Mock(return_value=True)
    monkeypatch.setattr(cv_saver, "save_preview_to_results", writer)
    assert controller.save_ready_result("one")
    owner.selection_coordinator.on_element_selected_from_panel.assert_not_called()
    writer.assert_called_once_with(
        panel, panel._last_result_frame.preview_qimg,
        select_element_id="one", result_frame=panel._last_result_frame,
    )
    assert not controller.state_for("one").result_saved
    assert elements["one"].properties == saved


@pytest.mark.parametrize("saved_ready", [False, True])
def test_superseded_automatic_completion_cannot_replace_current_lifecycle(
    qtbot, monkeypatch, saved_ready,
):
    from screen_selector.cv.panel.apply_handler import _handle_apply_job_result

    panel = AutoPanel(qtbot, monkeypatch)
    elements = {"one": ScreenElement(id="one", x1=0, y1=0, x2=32, y2=32)}
    writes = []
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(get_element_by_id=elements.get),
        canvas_controller=SimpleNamespace(update_element=lambda value: (
            writes.append(value), elements.update({value.id: value})
        )),
    )
    controller = DeferredCVBindingController(owner, panel)
    assign_current_test_workflow(panel, controller)
    panel.apply(force_save=False, automatic=True)
    old = panel.submitted[-1]
    panel.automatic_compute.request(force_save=True)
    panel.automatic_compute.timer.stop()
    panel.apply(force_save=True, automatic=True)
    latest = panel.submitted[-1]
    assert latest.automatic_revision > old.automatic_revision
    if saved_ready:
        controller.record_saved_artifact({
            "element_id": "one", "run_id": "latest-run",
            "primary_output_artifact_ref": "cv/latest/output.png",
            "spatial_provenance": _receipt_provenance(panel.context),
        })
    state = controller.state_for("one")
    assert state.state is (CanvasCVLifecycle.READY if saved_ready else CanvasCVLifecycle.RUNNING)
    writes.clear()
    batch = object()
    controller._batch = [batch]
    panel._selection_context_status = "editing"

    # Reproduce the real early geometry-edit branch which emits terminal stale
    # before the publication owner checks the superseded automatic revision.
    publication = _handle_apply_job_result(panel, object(), old)

    assert publication.reason == "geometry_editing"
    assert controller.state_for("one") == state
    assert controller._batch == [batch]
    assert writes == []
    panel._selection_context_status = ""
    panel.automatic_compute.shutdown()


@pytest.mark.parametrize("known", ["ready", "assigned", "pending"])
@pytest.mark.parametrize("end", ["settings changed", "object left", "left at delivery", "cancelled"])
def test_discarded_run_returns_the_object_to_its_state_before_the_run(
    qtbot, monkeypatch, known, end,
):
    from runtime.qt_jobs import JobStatus
    from screen_selector.cv.panel.apply_handler import _handle_apply_job_result

    panel = AutoPanel(qtbot, monkeypatch)
    elements = {"one": ScreenElement(id="one", x1=0, y1=0, x2=32, y2=32)}
    repaints = []
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(get_element_by_id=elements.get),
        canvas_controller=SimpleNamespace(
            update_element=lambda value: elements.update({value.id: value}),
            update_view=lambda: repaints.append(1)),
    )
    controller = DeferredCVBindingController(owner, panel)
    assign_current_test_workflow(panel, controller)
    before = controller.state_for("one")
    if known == "ready":  # a result which is not saved yet
        before = controller.cv_states.put(replace(before, state=CanvasCVLifecycle.READY))
    elif known == "pending":  # the run takes the offer to calculate, so it does not come back
        controller.cv_states.put(replace(before, state=CanvasCVLifecycle.PENDING, message="slow"))
    panel.apply(force_save=False, automatic=True)
    run = panel.submitted[-1]
    assert controller.cv_states.get("one").state is CanvasCVLifecycle.RUNNING

    status, reason = {"left at delivery": (JobStatus.STALE, "source_changed"),
                      "cancelled": (JobStatus.CANCELLED, "cancelled")}.get(end, (None, "superseded"))
    if status is None:
        panel.automatic_compute.invalidate()
    if end in {"object left", "left at delivery"}:
        panel.context = panel.context.from_value({**panel.context.to_dict(), "element_id": "two"})
    result = SimpleNamespace(status=status, value=None, error=None, request=SimpleNamespace(job_id="job"))
    assert _handle_apply_job_result(panel, result, run).reason == reason

    assert controller.state_for("one") == before
    assert repaints


@pytest.mark.parametrize("manual", [False, True])
def test_manual_or_previous_roi_terminal_completion_still_updates_its_lifecycle(
    qtbot, monkeypatch, manual,
):
    panel = AutoPanel(qtbot, monkeypatch)
    elements = {"one": ScreenElement(id="one", x1=0, y1=0, x2=32, y2=32)}
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(get_element_by_id=elements.get),
        canvas_controller=SimpleNamespace(update_element=lambda value: elements.update({value.id: value})),
    )
    controller = DeferredCVBindingController(owner, panel)
    assign_current_test_workflow(panel, controller)
    panel.apply(force_save=False, automatic=not manual)
    old = panel.submitted[-1]
    panel.automatic_compute.invalidate()
    if not manual:
        panel.context = panel.context.from_value({**panel.context.to_dict(), "element_id": "two"})

    controller._on_completed(old, "stale", False)

    assert controller.cv_states.get("one").state is CanvasCVLifecycle.STALE


def test_manual_apply_persists_binding_when_cost_policy_is_disabled(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch, mode="Text / OCR")
    panel.auto_compute_cost_chk.setChecked(False)
    elements = {"one": ScreenElement(id="one", x1=0, y1=0, x2=32, y2=32)}
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(
            get_element_by_id=elements.get, elements=elements
        ),
        canvas_controller=SimpleNamespace(
            update_element=lambda value: elements.update({value.id: value})
        ),
    )
    controller = DeferredCVBindingController(owner, panel)
    assign_current_test_workflow(panel, controller)
    panel.apply(force_save=True, automatic=False)
    assert controller.has_binding("one")
    # The project keeps the recipe only: a run is the business of its window.
    assert set(elements["one"].properties) == {PROPERTY_KEY}


def test_element_owned_source_identity_is_not_a_runtime_revision_counter(
    qtbot, monkeypatch
):
    panel = AutoPanel(qtbot, monkeypatch, mode="Edges")
    elements = {
        "one": ScreenElement(
            id="one",
            x1=0,
            y1=0,
            x2=32,
            y2=32,
            properties={"geometry_source_revision": "sha256:" + "a" * 64},
        )
    }
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(
            get_element_by_id=elements.get, elements=elements
        ),
        canvas_controller=SimpleNamespace(
            update_element=lambda value: elements.update({value.id: value})
        ),
    )
    controller = DeferredCVBindingController(owner, panel)
    assign_current_test_workflow(panel, controller)
    panel.apply(force_save=False, automatic=True)

    # Switching Canvas to another image changes its runtime source counter;
    # querying this unselected element must use its persisted context instead.
    panel.context = panel.context.from_value(
        {
            **panel.context.to_dict(),
            "element_id": "two",
            "source_revision": 99,
        }
    )
    state = controller.state_for("one")
    assert state is not None and state.state is CanvasCVLifecycle.RUNNING

    # The run answers for the image it read: on another one there is only the recipe.
    elements["one"].properties["geometry_source_revision"] = "sha256:" + "b" * 64
    assert controller.state_for("one").state is CanvasCVLifecycle.ASSIGNED


def test_real_canvas_source_hash_is_distinct_from_runtime_context_revision(
    qtbot, monkeypatch
):
    window = QWidget()
    qtbot.addWidget(window)
    view = CanvasWidgetView(parent=window)
    graph = GraphManager()
    owner = SimpleNamespace(
        settings_manager=SimpleNamespace(
            get_setting=lambda _key, default=None, expected_type=None: default
        ),
        ui_manager=SimpleNamespace(auto_finalize_if_pending=lambda: None),
        mark_dirty=lambda: None,
    )
    canvas = CanvasController(view, graph, graph, graph.elements, owner, parent=window)
    owner.canvas_controller = canvas
    image = QImage(32, 32, QImage.Format.Format_RGBA8888)
    image.fill(QColor(1, 2, 3))
    source_hash = "sha256:" + "a" * 64
    source = CanvasImageSource.from_qimage(
        image,
        context=CanvasImageContext.from_image_size(
            width=32,
            height=32,
            capture_context={"source_image_sha256": source_hash},
        ),
        source_ref="canvas-a.png",
    )
    canvas.set_image_source(source)
    element = ScreenElement(
        id="one",
        x1=0,
        y1=0,
        x2=16,
        y2=16,
        properties={"geometry_source_revision": source_hash},
    )
    graph.elements[element.id] = element
    context = canvas.build_selection_context_token(element.id)
    assert isinstance(context.source_revision, int)
    assert context.source_revision != source_hash
    element.properties[PROPERTY_KEY] = dict(BINDING)
    element.properties[RESULT_KEY] = _saved(element)
    panel = AutoPanel(qtbot, monkeypatch)
    panel.current_selection_context_token = (
        lambda: canvas.build_selection_context_token(element.id)
    )
    controller = DeferredCVBindingController(
        SimpleNamespace(selection_manager=graph, canvas_controller=canvas),
        panel,
    )
    element.properties["geometry_source_revision"] = source_hash.removeprefix("sha256:")
    assert controller.state_for(element.id).state is CanvasCVLifecycle.READY
    element.properties["geometry_source_revision"] = source_hash
    canvas.set_image_source(
        CanvasImageSource.from_qimage(image, source_ref="canvas-b.png")
    )
    assert controller.state_for(element.id).state is CanvasCVLifecycle.READY
    element.properties["geometry_source_revision"] = "sha256:" + "b" * 64
    assert controller.state_for(element.id).state is CanvasCVLifecycle.STALE


def test_selected_batch_is_serial_and_cancel_clears_remaining_work(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch)
    elements = {
        key: ScreenElement(id=key, x1=0, y1=0, x2=32, y2=32) for key in ("one", "two")
    }
    cancel = Mock(return_value=True)
    panel.context_ports.jobs.cancel = cancel
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(get_element_by_id=elements.get),
        canvas_controller=SimpleNamespace(
            update_element=lambda value: elements.update({value.id: value})
        ),
    )
    controller = DeferredCVBindingController(owner, panel)
    for key in elements:
        controller.cv_states.put(CanvasCVState(key, ComputeBasis("fixed", 0, ""), context_key="ctx-" + key))
    controller.has_binding = lambda element_id: element_id in {"one", "two"}
    controller.availability_for = lambda element_id: {
        "available": element_id in {"one", "two"},
        "reason": "no_binding",
    }
    controller.run = Mock(return_value=True)
    controller.state_for = lambda element_id: controller.cv_states.get(element_id)
    # This queue-only test supplies no execution recipe; recipe/lifecycle
    # isolation is exercised by the real request regression separately.
    controller._bound_element_for_request = lambda request: controller.cv_states.element_for_context(request.context_revision)
    outcome = controller.run_selected(["one", "two", "missing"])
    assert outcome["queued"] == ("one", "two")
    assert outcome["unavailable"] == (
        {"element_id": "missing", "reason": "no_binding"},
    )
    controller.run.assert_called_once_with("one")
    controller._on_completed(SimpleNamespace(context_revision="ctx-one"), "ready", True)
    assert controller.run.call_count == 1
    qtbot.waitUntil(lambda: controller.run.call_count == 2)
    controller.run.assert_called_with("two")
    assert controller.cancel_selected_runs()
    cancel.assert_called_once()
    assert controller._batch == []


def test_saver_receipt_is_required_before_durable_ready_state(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch)
    elements = {"one": ScreenElement(id="one", x1=0, y1=0, x2=32, y2=32)}
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(
            get_element_by_id=elements.get, elements=elements
        ),
        canvas_controller=SimpleNamespace(
            update_element=lambda value: elements.update({value.id: value})
        ),
    )
    controller = DeferredCVBindingController(owner, panel)
    assign_current_test_workflow(panel, controller)
    panel.apply(force_save=False, automatic=True)
    request = panel.submitted[0]
    controller._on_completed(request, "ready", True)
    assert not controller.state_for("one").result_saved
    receipt = {
        "element_id": "one",
        "run_id": "run-1",
        "primary_output_artifact_ref": "cv/run-1/output.png",
        "primary_output_sha256": "abc",
        # Result storage re-encodes the source as a canonical PNG, so this
        # artifact digest deliberately differs from the Canvas source identity.
        "spatial_provenance": _receipt_provenance(panel.context),
    }
    # Replacing the element during a geometry gesture would break the gesture.
    panel._selection_context_status = "editing"
    controller.record_saved_artifact(receipt)
    assert RESULT_KEY not in elements["one"].properties
    panel._selection_context_status = ""
    controller.record_saved_artifact(receipt)
    state = controller.state_for("one")
    assert state.result_saved and state.result["run_id"] == "run-1"
    decoded = screen_element_from_dict(screen_element_to_dict(elements["one"]))
    assert saved_state(decoded).state is CanvasCVLifecycle.READY
    assert decoded.properties[RESULT_KEY] == elements["one"].properties[RESULT_KEY]

    elements["one"].geometry_revision += 1
    # The active panel may now be browsing another item; stale is computed
    # from the saved element's canonical geometry, not the displayed source.
    assert controller.state_for("one").state is CanvasCVLifecycle.STALE


@pytest.mark.parametrize("text", ["recognized text", ""])
def test_saver_receipt_marks_text_only_inline_results_ready(
    qtbot, monkeypatch, text
):
    panel = AutoPanel(qtbot, monkeypatch)
    elements = {"one": ScreenElement(id="one", x1=0, y1=0, x2=32, y2=32)}
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(
            get_element_by_id=elements.get, elements=elements
        ),
        canvas_controller=SimpleNamespace(
            update_element=lambda value: elements.update({value.id: value})
        ),
    )
    controller = DeferredCVBindingController(owner, panel)
    assign_current_test_workflow(panel, controller)
    panel.apply(force_save=False, automatic=True)

    receipt = {
        "element_id": "one",
        "run_id": "run-inline-text",
        "primary_output_kind": "text",
        "primary_output_source": "structured_result",
        "primary_output_artifact_ref": "",
        "structured_results": [
            {
                "kind": "returned_data",
                "storage": "inline",
                "value": {
                    "text": text,
                    "canonical_payload_keys": ["text"],
                },
            }
        ],
        "spatial_provenance": _receipt_provenance(panel.context),
    }
    controller.record_saved_artifact({**receipt, "run_id": ""})
    assert controller.state_for("one").result_saved is False
    controller.record_saved_artifact(receipt)

    state = controller.state_for("one")
    assert state.state is CanvasCVLifecycle.READY
    assert state.result_saved is True
    assert state.result == {
        "run_id": "run-inline-text",
        "artifact_ref": "",
        "artifact_sha256": "",
    }
    assert saved_state(elements["one"]).state is CanvasCVLifecycle.READY


def test_saver_receipt_rejects_a_different_geometry_source_identity(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch)
    elements = {"one": ScreenElement(id="one", x1=0, y1=0, x2=32, y2=32,
                                     properties={"geometry_source_revision": "test-source"})}
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(
            get_element_by_id=elements.get, elements=elements
        ),
        canvas_controller=SimpleNamespace(
            update_element=lambda value: elements.update({value.id: value})
        ),
    )
    controller = DeferredCVBindingController(owner, panel)
    assign_current_test_workflow(panel, controller)
    panel.apply(force_save=False, automatic=True)
    controller._on_completed(panel.submitted[0], "ready", True)
    controller.record_saved_artifact(
        {
            "element_id": "one",
            "run_id": "foreign-origin",
            "primary_output_artifact_ref": "cv/foreign-origin/output.png",
            "spatial_provenance": _receipt_provenance(
                panel.context,
                source_revision="other-canvas-source",
            ),
        }
    )
    assert not controller.state_for("one").result_saved


def test_saver_receipt_cannot_promote_a_late_or_unrelated_callback(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch)
    elements = {
        key: ScreenElement(id=key, x1=0, y1=0, x2=32, y2=32) for key in ("one", "two")
    }
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(
            get_element_by_id=elements.get, elements=elements
        ),
        canvas_controller=SimpleNamespace(
            update_element=lambda value: elements.update({value.id: value})
        ),
    )
    controller = DeferredCVBindingController(owner, panel)
    assign_current_test_workflow(panel, controller)
    panel.apply(force_save=False, automatic=True)
    saved_context = panel.context.to_dict()

    # The sender finished while ROI one was current, but Qt delivered its
    # receipt after ROI two became active.
    panel.context = panel.context.from_value({**saved_context, "element_id": "two"})
    controller.record_saved_artifact(
        {
            "element_id": "one",
            "run_id": "late-run",
            "primary_output_artifact_ref": "cv/late-run/output.png",
            "spatial_provenance": _receipt_provenance(
                panel.context.from_value(saved_context),
            ),
        }
    )
    assert not controller.cv_states.get("one").result_saved
    assert RESULT_KEY not in elements["one"].properties

    # A CV save for another panel consumer also cannot manufacture a Canvas
    # lifecycle for an element that never received a Canvas CV binding.
    panel.context = panel.context.from_value(saved_context)
    controller.record_saved_artifact(
        {
            "element_id": "two",
            "run_id": "other-run",
            "primary_output_artifact_ref": "cv/other-run/output.png",
            "spatial_provenance": _receipt_provenance(
                panel.context.from_value(saved_context),
            ),
        }
    )
    assert controller.cv_states.get("two") is None


def test_candidate_apply_marks_only_the_exact_current_cv_receipt(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch)
    elements = {"one": ScreenElement(id="one", x1=0, y1=0, x2=32, y2=32)}
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(
            get_element_by_id=elements.get, elements=elements
        ),
        canvas_controller=SimpleNamespace(
            update_element=lambda value: elements.update({value.id: value})
        ),
    )
    controller = DeferredCVBindingController(owner, panel)
    assign_current_test_workflow(panel, controller)
    panel.apply(force_save=False, automatic=True)
    panel.mw = owner
    owner.deferred_cv_binding = controller
    controller.record_saved_artifact(
        {
            "element_id": "one",
            "run_id": "run-1",
            "primary_output_artifact_ref": "cv/run-1/output.png",
            "spatial_provenance": _receipt_provenance(panel.context),
        }
    )
    assert not mark_canvas_cv_result_applied(
        panel,
        {
            "element_id": "one",
            "run_id": "wrong",
            "artifact_ref": "cv/run-1/output.png",
        },
    )
    assert mark_canvas_cv_result_applied(
        panel,
        {
            "element_id": "one",
            "run_id": "run-1",
            "artifact_ref": "cv/run-1/output.png",
        },
    )
    assert controller.state_for("one").result_applied
