from types import SimpleNamespace
from unittest.mock import Mock
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from schemas.project_validation import canonical_project_schema_validator

from screen_selector.selector.application.authoring.cv_state import (CanvasCVLifecycle, CanvasCVState, CanvasCVStateStore, action_label, lifecycle_from_state, state_from_lifecycle)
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
from screen_selector.cv.deferred_binding import PROPERTY_KEY


def _receipt_provenance(
    context, *, source_revision="test-source", artifact_sha256="sha256:" + "f" * 64
):
    return {
        "canonical_source_sha256": artifact_sha256,
        "selection_context": context.to_dict(),
        "selection_geometry": {"source": {"revision": source_revision}},
    }


def test_canvas_cv_state_marks_source_or_geometry_context_as_stale():
    states = CanvasCVStateStore()
    states.assigned("one", "project|one|2|3|source")
    assert (
        states.get("one", context_key="project|one|2|3|source").state
        is CanvasCVLifecycle.ASSIGNED
    )
    stale = states.get("one", context_key="project|one|3|3|source")
    assert stale.state is CanvasCVLifecycle.STALE
    assert stale.message == "Source or geometry changed after CV was assigned."
    states.transition("one", CanvasCVLifecycle.READY, result_saved=False)
    assert action_label(states.get("one")) == QCoreApplication.translate(
        "CanvasCVLifecycle", "Save CV result"
    )
    states.transition("one", CanvasCVLifecycle.READY, result_saved=True)
    assert action_label(states.get("one")) == QCoreApplication.translate(
        "CanvasCVLifecycle", "Recompute CV"
    )


def test_invalid_persisted_cv_context_does_not_break_canvas_or_rewrite_project(qtbot, monkeypatch):
    from copy import deepcopy
    panel = AutoPanel(qtbot, monkeypatch)
    elements = {"one": ScreenElement(id="one", x1=0, y1=0, x2=32, y2=32)}
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(get_element_by_id=elements.get, elements=elements),
        canvas_controller=SimpleNamespace(update_element=lambda value: elements.update({value.id: value})),
    )
    controller = DeferredCVBindingController(owner, panel)
    assign_current_test_workflow(panel, controller)
    panel.apply(force_save=False, automatic=True)
    raw = elements["one"].properties["cv_compute_lifecycle"]
    raw["intent"]["selection_context"]["source_revision"] = "a" * 64
    original = deepcopy(elements["one"].properties)
    controller.cv_states._items.clear()
    panel.context = panel.context.from_value({**panel.context.to_dict(), "element_id": "two"})
    for _ in range(3):
        state = controller.state_for("one")
        assert state.state is CanvasCVLifecycle.ERROR
        assert state.message == "invalid_selection_context"
        assert not state.result_saved and state.result is None
    assert elements["one"].properties == original


def test_durable_lifecycle_requires_saved_result_receipt_and_normalizes_running():
    binding = {"recipe": "intent", "source_ref": "source"}
    context = {
        "project_ref": "p",
        "element_id": "one",
        "geometry_revision": 2,
        "source_revision": 3,
        "source_ref": "source",
        "frame_ref": "",
        "timeline_id": "",
        "timeline_revision": 0,
        "frame_index": -1,
    }
    running = lifecycle_from_state(
        CanvasCVState("one", "p|one|2|3|source", CanvasCVLifecycle.RUNNING),
        binding,
        context,
    )
    assert running["state"] == "pending"
    ready = lifecycle_from_state(
        CanvasCVState(
            "one",
            "p|one|2|3|source",
            CanvasCVLifecycle.READY,
            result_saved=True,
            result={
                "run_id": "run-1",
                "artifact_ref": "cv/run-1/output.png",
                "artifact_sha256": "",
            },
        ),
        binding,
        context,
    )
    restored = state_from_lifecycle("one", ready, binding)
    assert restored.state is CanvasCVLifecycle.READY and restored.result_saved
    assert restored.result["artifact_ref"] == "cv/run-1/output.png"
    schema = json.loads(
        (
            Path(__file__).parents[1]
            / "schemas"
            / "screph-cv-compute-lifecycle-1.0.0.schema.json"
        ).read_text(encoding="utf-8")
    )
    Draft202012Validator(schema).validate(ready)
    canonical_project_schema_validator().evolve(
        schema={"$ref": schema["$id"]}
    ).validate(ready)


def test_durable_lifecycle_accepts_structured_inline_result_without_artifact():
    binding = {"recipe": "intent", "source_ref": "source"}
    context = {
        "project_ref": "p",
        "element_id": "one",
        "geometry_revision": 2,
        "source_revision": 3,
        "source_ref": "source",
        "frame_ref": "",
        "timeline_id": "",
        "timeline_revision": 0,
        "frame_index": -1,
    }
    ready = lifecycle_from_state(
        CanvasCVState(
            "one",
            "p|one|2|3|source",
            CanvasCVLifecycle.READY,
            result_saved=True,
            result={
                "run_id": "run-inline-text",
                "artifact_ref": "",
                "artifact_sha256": "",
            },
        ),
        binding,
        context,
    )

    assert state_from_lifecycle("one", ready, binding).result_saved is True
    assert ready["result"]["artifact_ref"] == ""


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
    from dataclasses import replace

    panel = AutoPanel(qtbot, monkeypatch)
    elements = {"one": ScreenElement(id="one", x1=0, y1=0, x2=32, y2=32)}
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(get_element_by_id=elements.get),
        canvas_controller=SimpleNamespace(update_element=lambda value: elements.update({value.id: value})),
    )
    controller = DeferredCVBindingController(owner, panel)
    previous = assign_current_test_workflow(panel, controller)
    lifecycle = elements["one"].properties["cv_compute_lifecycle"]
    lifecycle.update(state="stale", message="source_published")
    saved = deepcopy(lifecycle)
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
    assert elements["one"].properties["cv_compute_lifecycle"] == saved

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
    assert elements["one"].properties["cv_compute_lifecycle"] == saved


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
    assert controller.cv_states.get("one") == state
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
    before = controller.cv_states.get("one")
    if known == "ready":
        before = controller.cv_states.transition("one", CanvasCVLifecycle.READY, result_saved=True)
    elif known == "pending":  # the run takes the offer to calculate, so it does not come back
        controller.cv_states.transition("one", CanvasCVLifecycle.PENDING, message="slow")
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

    assert controller.cv_states.get("one") == before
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
    assert elements["one"].properties["cv_compute_lifecycle"]["state"] == "assigned"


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

    elements["one"].properties["geometry_source_revision"] = "sha256:" + "b" * 64
    assert controller.state_for("one").state is CanvasCVLifecycle.STALE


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
    binding = {
        "format": "screph.cv-compute-binding.v1",
        "mode": "Edges",
        "ui_mode": "single_method",
        "cv_mode": "general",
        "params": {},
        "pipeline": {},
        "graph": {},
        "full_image": False,
        "source_ref": "canvas-a.png",
        "source_sha256": source_hash,
        "presentation_id": "",
        "presentation_recipe_hash": "",
    }
    lifecycle = lifecycle_from_state(
        CanvasCVState(element.id, context.stable_key),
        binding,
        context.to_dict(),
        source_identity=source_hash,
    )
    element.properties.update(
        {PROPERTY_KEY: binding, "cv_compute_lifecycle": lifecycle}
    )
    panel = AutoPanel(qtbot, monkeypatch)
    panel.current_selection_context_token = (
        lambda: canvas.build_selection_context_token(element.id)
    )
    controller = DeferredCVBindingController(
        SimpleNamespace(selection_manager=graph, canvas_controller=canvas),
        panel,
    )
    controller.cv_states.assigned(element.id, context.stable_key)
    element.properties["geometry_source_revision"] = source_hash.removeprefix("sha256:")
    assert controller.state_for(element.id).state is CanvasCVLifecycle.ASSIGNED
    element.properties["geometry_source_revision"] = source_hash
    canvas.set_image_source(
        CanvasImageSource.from_qimage(image, source_ref="canvas-b.png")
    )
    assert controller.state_for(element.id).state is CanvasCVLifecycle.ASSIGNED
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
    controller.cv_states.assigned("one", "ctx-one")
    controller.cv_states.assigned("two", "ctx-two")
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
    monkeypatch.setattr(
        "screen_selector.selector.application.deferred_cv_binding.element_binding",
        lambda _element: {"recipe": "fixed"},
    )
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
    controller.record_saved_artifact(
        {
            "element_id": "one",
            "run_id": "run-1",
            "primary_output_artifact_ref": "cv/run-1/output.png",
            "primary_output_sha256": "abc",
            # Result storage re-encodes the source as a canonical PNG, so this
            # artifact digest deliberately differs from the Canvas source identity.
            "spatial_provenance": _receipt_provenance(panel.context),
        }
    )
    state = controller.state_for("one")
    assert state.result_saved and state.result["run_id"] == "run-1"
    assert elements["one"].properties["cv_compute_lifecycle"]["state"] == "ready"
    decoded = screen_element_from_dict(screen_element_to_dict(elements["one"]))
    assert (
        decoded.properties["cv_compute_lifecycle"]
        == elements["one"].properties["cv_compute_lifecycle"]
    )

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
    assert elements["one"].properties["cv_compute_lifecycle"]["state"] == "ready"


def test_saver_receipt_rejects_a_different_geometry_source_identity(qtbot, monkeypatch):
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
    assert "cv_compute_lifecycle" in elements["one"].properties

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
