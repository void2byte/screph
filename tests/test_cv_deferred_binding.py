from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from screen_selector.cv.pipeline.models import (
    PipelineSpec,
    new_step,
    serialize_pipeline_spec,
)
from screen_selector.cv.pipeline.method_graph_ui.adapters import (
    pipeline_spec_to_graph_spec,
)
from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec

from screen_selector.cv.deferred_binding import (
    PROPERTY_KEY,
    binding_from_request,
    element_binding,
)
from screen_selector.selector.application.deferred_cv_binding import (
    DeferredCVBindingController,
)
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.persistence.serializers import (
    screen_element_to_dict,
    screen_element_from_dict,
)
from test_cv_automatic_compute import AutoPanel, assign_current_test_workflow


@pytest.mark.parametrize("automatic", [False, True])
def test_unsaved_source_does_not_escape_automatic_binding_slot_or_block_run(
    qtbot, monkeypatch, automatic
):
    panel = AutoPanel(qtbot, monkeypatch)
    panel.context = replace(panel.context, source_ref="")
    elements = {"one": ScreenElement(id="one", x1=0, y1=0, x2=32, y2=32)}
    update = Mock()
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(get_element_by_id=elements.get),
        canvas_controller=SimpleNamespace(update_element=update),
        update_status_bar=Mock(),
    )
    service = DeferredCVBindingController(owner, panel)
    published_result = object()
    panel._last_result_frame = published_result
    parameters = {"threshold1": 23}
    panel.method_params_editor.get_params = lambda: parameters

    # exercise the real admission signal, without overriding the strict owner
    panel.apply(force_save=not automatic, automatic=automatic, explicit_run=not automatic)

    assert len(panel.submitted) == 1
    request = panel.submitted[0]
    assert request.force_save is (not automatic)
    assert panel.automatic_compute.accepts_result(request)
    assert panel._last_result_frame is published_result
    assert panel.method_params_editor.get_params() == parameters
    assert element_binding(elements["one"]) is None
    assert service.cv_states.get("one") is None
    update.assert_not_called()
    if automatic:
        owner.update_status_bar.assert_not_called()
    else:
        message = owner.update_status_bar.call_args.args[0]
        assert "no saved source reference" in message
        assert "Save the source/project" in message
    # Explicit assignment still enforces exactly the same source guard.
    with pytest.raises(ValueError, match="no saved source reference"):
        service.assign_request(request, element_id="one")
    update.assert_not_called()


def test_automatic_binding_rejects_digest_mismatch_without_mutation(
    qtbot, monkeypatch
):
    panel = AutoPanel(qtbot, monkeypatch)
    element = ScreenElement(id="one", x1=0, y1=0, x2=32, y2=32)
    element.properties = {"geometry_source_sha256": "different-digest"}
    input_port = panel.context_ports.input
    capture = input_port.capture_full_image
    monkeypatch.setattr(input_port, "capture_full_image", lambda current: replace(
        capture(current), canonical_source_sha256="sha256:" + "a" * 64,
        roi_input_token={"canonical_source_sha256": "sha256:" + "a" * 64},
    ))
    monkeypatch.setattr(input_port, "capture_selected_roi", input_port.capture_full_image)
    update = Mock()
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(get_element_by_id=lambda _: element),
        canvas_controller=SimpleNamespace(update_element=update),
        update_status_bar=Mock(),
    )
    service = DeferredCVBindingController(owner, panel)
    panel.apply(force_save=True, explicit_run=True)
    request = panel.submitted[0]
    # A captured request with a source digest is required for this guard.
    assert binding_from_request(request)["source_sha256"]
    assert element_binding(element) is None
    assert service.cv_states.get("one") is None
    update.assert_not_called()
    assert "different image digests" in owner.update_status_bar.call_args.args[0]
    with pytest.raises(ValueError, match="different image digests"):
        service.validate_assignment(request, element_id="one")

    # The same Capture frame under another digest (Save re-pointed the element
    # to the saved file) is the element's own image.
    frame = "asset@revision:352"
    element.properties["geometry_source_frame_ref"] = frame
    with pytest.raises(ValueError, match="different image digests"):
        service.validate_assignment(request, element_id="one")  # the panel shows no Capture frame
    panel.context = replace(panel.context, frame_ref=frame)
    request = replace(request, context_revision=panel.context.stable_key)
    assert service.validate_assignment(request, element_id="one") == binding_from_request(request)
    element.properties["geometry_source_frame_ref"] = "asset@revision:353"
    with pytest.raises(ValueError, match="different image digests"):
        service.validate_assignment(request, element_id="one")


def test_automatic_binding_does_not_hide_canvas_write_failure(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch)
    element = ScreenElement(id="one", x1=0, y1=0, x2=32, y2=32)
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(get_element_by_id=lambda _: element),
        canvas_controller=SimpleNamespace(
            update_element=Mock(side_effect=RuntimeError("canonical write failed"))
        ),
        update_status_bar=Mock(),
    )
    service = DeferredCVBindingController(owner, panel)
    panel.automatic_compute.authored_apply.disconnect(service.remember)
    panel.apply(force_save=False, explicit_run=True)
    with pytest.raises(RuntimeError, match="canonical write failed"):
        service.remember(panel.submitted[0])
    owner.update_status_bar.assert_not_called()


def test_deferred_config_uses_canvas_mutation_and_round_trips_without_pixels(
    qtbot, monkeypatch
):
    panel = AutoPanel(qtbot, monkeypatch, mode="Text / OCR")
    elements = {"one": ScreenElement(id="one", x1=0, y1=0, x2=32, y2=32)}
    writes = []

    def update(element):
        writes.append(element)
        elements[element.id] = element

    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(get_element_by_id=elements.get),
        canvas_controller=SimpleNamespace(update_element=update),
    )
    binding = DeferredCVBindingController(owner, panel)
    assign_current_test_workflow(panel, binding)
    panel.apply(force_save=False, automatic=True)
    assert len(writes) == 1 and not panel.submitted
    element = elements["one"]
    stored = element_binding(element)
    assert stored["mode"] == "Text / OCR" and stored["source_ref"] == "test-source"
    assert "image" not in stored and "result" not in stored
    from schemas.project_validation import canonical_project_schema_validator
    from jsonschema import ValidationError

    validator = canonical_project_schema_validator().evolve(
        schema={
            "$ref": "https://screph.local/schemas/screph-cv-compute-binding-1.0.0.schema.json"
        }
    )
    validator.validate(stored)
    with pytest.raises(ValidationError):
        validator.validate({**stored, "full_image": "yes"})
    decoded = screen_element_from_dict(screen_element_to_dict(element))
    assert element_binding(decoded) == stored
    panel.apply(force_save=False, automatic=True)
    assert len(writes) == 1
    assert binding.has_binding("one")
    element.properties[PROPERTY_KEY]["format"] = "invalid"
    with pytest.raises(ValueError):
        screen_element_to_dict(element)


def test_context_menu_refuses_another_source_before_restoring_or_running(
    qtbot, monkeypatch
):
    panel = AutoPanel(qtbot, monkeypatch, mode="Text / OCR")
    elements = {"one": ScreenElement(id="one", x1=0, y1=0, x2=32, y2=32)}
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(get_element_by_id=elements.get),
        canvas_controller=SimpleNamespace(
            update_element=lambda e: elements.update({e.id: e})
        ),
        selection_coordinator=SimpleNamespace(on_element_selected_from_panel=Mock()),
        update_status_bar=Mock(),
    )
    binding = DeferredCVBindingController(owner, panel)
    assign_current_test_workflow(panel, binding)
    panel.apply(force_save=False, automatic=True)
    panel.roi_source_router = SimpleNamespace(
        refresh=lambda: SimpleNamespace(
            available=True,
            token=SimpleNamespace(canonical_source_ref="different-source"),
        )
    )
    assert not binding.run("one")
    assert not panel.submitted
    owner.update_status_bar.assert_called_once()
    owner.selection_coordinator.on_element_selected_from_panel.assert_called_once_with(
        "one"
    )


@pytest.mark.parametrize(
    "runtime", ["single_method", "pipeline_linear", "pipeline_graph"]
)
def test_context_menu_restores_bound_configuration_and_saves_to_anchor(
    qtbot, monkeypatch, runtime
):
    panel = AutoPanel(qtbot, monkeypatch, mode="Text / OCR")
    elements = {"one": ScreenElement(id="one", x1=0, y1=0, x2=32, y2=32)}
    owner = SimpleNamespace(
        selection_manager=SimpleNamespace(get_element_by_id=elements.get),
        canvas_controller=SimpleNamespace(
            update_element=lambda e: elements.update({e.id: e})
        ),
        selection_coordinator=SimpleNamespace(on_element_selected_from_panel=Mock()),
        update_status_bar=Mock(),
    )
    service = DeferredCVBindingController(owner, panel)
    assign_current_test_workflow(panel, service)
    panel.apply(force_save=False, automatic=True)
    binding = elements["one"].properties[PROPERTY_KEY]
    spec = PipelineSpec(steps=[new_step("canny", {"threshold1": 23})])
    if runtime != "single_method":
        binding.update(
            mode="Pipeline", ui_mode=runtime, pipeline=serialize_pipeline_spec(spec)
        )
        if runtime == "pipeline_graph":
            binding["graph"] = serialize_graph_spec(pipeline_spec_to_graph_spec(spec))
    else:
        binding["params"] = {"language": "deu"}
    panel.roi_source_router = SimpleNamespace(
        refresh=lambda: SimpleNamespace(
            available=True,
            token=SimpleNamespace(canonical_source_ref="test-source", derived=False),
        )
    )
    restore_mode = Mock(return_value=True)
    monkeypatch.setattr(
        "screen_selector.selector.application.deferred_cv_binding.restore_algo_mode_selection",
        restore_mode,
    )
    panel.method_params_editor.update_params = Mock()
    panel.pipeline_editor = SimpleNamespace(
        hydrate_spec=Mock(),
        select_runtime_mode=Mock(),
        graph_host=SimpleNamespace(hydrate_graph_spec=Mock()),
    )
    panel.apply = Mock()
    assert service.run("one")
    owner.selection_coordinator.on_element_selected_from_panel.assert_called_once_with(
        "one"
    )
    panel.apply.assert_called_once_with(force_save=True, show_warning_dialogs=True)
    assert not panel.automatic_compute.timer.isActive()
    if runtime == "single_method":
        panel.method_params_editor.update_params.assert_called_once_with(
            {"language": "deu"}
        )
    else:
        restored = panel.pipeline_editor.hydrate_spec.call_args.args[0]
        assert restored.steps[0].params["threshold1"] == 23
        panel.pipeline_editor.select_runtime_mode.assert_called_once_with(runtime)
        assert bool(panel.pipeline_editor.graph_host.hydrate_graph_spec.call_count) == (
            runtime == "pipeline_graph"
        )
