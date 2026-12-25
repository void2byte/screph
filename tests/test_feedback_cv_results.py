"""Actual CV result inspector snapshots and guarded local navigation."""

from dataclasses import replace
import json
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QVBoxLayout, QWidget

from feedback.cv_result_policy import validate_cv_result_metadata
from screen_selector.cv.context_feedback.results import CVResultProvider
from screen_selector.cv.pipeline.result_identity import ResultDisplay, ResultPublication
from screen_selector.cv.pipeline.ui.step_previews import StepPreviewsPanel
from screen_selector.cv.widgets.result_preview_label import ResultPreviewLabel
from test_feedback_authoring_providers import window_for
from test_feedback_artifact_providers import run_surface


def publication():
    return ResultPublication("native-job", "cv_apply", "project-1", 1, "a" * 64, "b" * 64, "chain")


def trace():
    image = QImage(16, 16, QImage.Format.Format_RGB888)
    image.fill(0)
    return [{"id": "step-one", "title": "PRIVATE TITLE", "status": "ok", "output_payloads": [
        {"port_key": "mask", "kind": "mask", "preview_qimg": image, "summary": "PRIVATE VALUE"}]},
        {"id": "step-two", "output_payloads": [{"port_key": "image", "kind": "image", "preview_qimg": image}]}]


@pytest.fixture
def surface(qtbot):
    panel = QWidget()
    editor = QWidget(panel)
    preview = StepPreviewsPanel(editor)
    QVBoxLayout(editor).addWidget(preview)
    QVBoxLayout(panel).addWidget(editor)
    window = window_for(qtbot, panel)
    editor.step_previews = preview
    panel.pipeline_editor = SimpleNamespace(linear_editor=editor)
    window.cv_panel_widget = panel
    preview.set_trace(trace(), publication=publication())
    qtbot.waitUntil(lambda: not preview.image_view.viewport().visibleRegion().isEmpty())
    yield CVResultProvider(window), preview, window


def checked(candidate):
    observation = candidate.snapshot()
    value = json.loads(observation.properties_json)
    validate_cv_result_metadata(observation.to_dict(), value)
    return observation, value


def test_output_metadata_and_comparison_use_exact_selected_materials(surface, monkeypatch):
    provider, preview, _ = surface
    # Capturing must never ask the image viewer for a pixel or refresh the trace.
    monkeypatch.setattr(preview, "set_trace", lambda *a, **k: pytest.fail("capture cannot republish"))
    observation, value = checked(provider._candidate(preview, "surface"))
    assert value["run_id"] == "native-job"
    assert value["outputs"][0]["port_key"] == "mask"
    assert "PRIVATE" not in observation.properties_json
    preview.compare_check.setChecked(True)
    comparison, value = checked(provider._candidate(preview, "surface", "comparison"))
    assert [output["stage_id"] for output in value["outputs"]] == ["step-one", "step-two"]
    actions = provider.observation_actions(comparison)
    preview.select_stage("step-two")
    actions.reveal()
    assert preview.selected_stage_id == "step-one"
    assert actions.refresh().id != comparison.id


@pytest.mark.parametrize("change", ["stage", "trace", "generation", "project", "publication"])
def test_candidate_rejects_replaced_or_retargeted_display(surface, change):
    provider, preview, window = surface
    candidate = provider._candidate(preview, "surface")
    observation = candidate.snapshot()
    actions = provider.observation_actions(observation)
    if change == "stage":
        preview.select_stage("step-two")
    elif change == "trace":
        preview.set_trace(trace())
    elif change == "generation":
        window.canvas_controller._project_generation += 1
    elif change == "project":
        window.canvas_controller.data_manager.current_project_id = "other-project"
    else:
        preview.result_publication = replace(publication(), run_id="new-job")
    with pytest.raises(ValueError):
        candidate.snapshot()
    if change != "stage":
        with pytest.raises(ValueError):
            actions.refresh()


def test_result_without_native_publication_does_not_become_latest_run(surface):
    provider, preview, _ = surface
    preview.set_trace(trace())
    with pytest.raises(ValueError, match="exact run"):
        provider._candidate(preview, "surface")


def test_route_remembers_exact_inspector_and_reference_pane_for_same_run(surface, qtbot):
    provider, first, window = surface
    panel = window.cv_panel_widget
    host = QWidget(panel)
    second = StepPreviewsPanel(host)
    QVBoxLayout(host).addWidget(second)
    panel.layout().addWidget(host)
    host.result_previews = second
    panel.pipeline_editor.graph_host = host
    first.parentWidget().hide()
    host.show()
    second.set_trace(trace(), publication=publication())
    second.compare_check.setChecked(True)
    qtbot.waitUntil(lambda: not second.reference_view.viewport().visibleRegion().isEmpty())
    observation = provider._candidate(second, "surface", "reference").snapshot()
    actions = provider.observation_actions(observation)
    second.select_stage("step-two")
    actions.reveal()
    assert second.selected_stage_id == "step-one"
    assert second.comparison_box.currentData() == ("step-two", ("output", "image"))
    assert actions.refresh().target == observation.target
    assert first.selected_stage_id == "step-one"


def test_main_preview_replacement_revokes_metadata_and_routes(qtbot):
    panel = QWidget()
    panel.preview = ResultPreviewLabel(panel)
    QVBoxLayout(panel).addWidget(panel.preview)
    window = window_for(qtbot, panel)
    window.cv_panel_widget = panel
    image = QPixmap(16, 16)
    image.fill()
    panel.preview.setPixmap(image)
    panel.preview.result_display = ResultDisplay(publication(), "result", "preview", "", "preview")
    provider = CVResultProvider(window)
    candidate = provider.targets_at(panel.preview.mapToGlobal(panel.preview.rect().center()), "surface", panel.preview)[0]
    observation, data = checked(candidate)
    assert data["outputs"][0]["scope"] == "result"
    actions = provider.observation_actions(observation)
    assert actions.refresh().id != observation.id
    panel.preview.setPixmap(image)
    with pytest.raises(ValueError):
        candidate.snapshot()
    with pytest.raises(ValueError):
        actions.reveal()


def test_main_mask_tile_keeps_actual_job_identity_and_old_tile_is_rejected(qtbot):
    import numpy as np
    from screen_selector.cv.pipeline.result_identity import publish_apply_identity
    from screen_selector.cv.panel.apply_handler import _set_last_frame_outputs, _set_result_preview
    from screen_selector.cv.panel.segmentation import _build_preview_output_items
    from screen_selector.cv.panel.selected_outputs_bar import SelectedOutputsBar

    panel = QWidget()
    panel.preview = ResultPreviewLabel(panel)
    panel.preview_outputs_bar = SelectedOutputsBar(panel)
    QVBoxLayout(panel).addWidget(panel.preview)
    panel.layout().addWidget(panel.preview_outputs_bar)
    window = window_for(qtbot, panel)
    window.cv_panel_widget = panel
    panel.mw = window
    panel.last_roi = np.zeros((16, 16, 3), dtype=np.uint8)
    mask = np.ones((16, 16), dtype=np.uint8) * 255
    image = QImage(16, 16, QImage.Format.Format_RGB888)
    image.fill(0)
    frame = SimpleNamespace(mask=mask, contours=[], detections=None, elements=None, text=None,
                            preview_qimg=image, metrics_with_status=lambda: {})
    frame.clone = lambda: frame
    request = SimpleNamespace(mode="Edges", context_revision="context", input_token_json="{}",
                              execution_recipe_hash="a" * 64)
    publish_apply_identity(panel, request, "actual-native-job", frame)
    _set_last_frame_outputs(panel, frame)
    _set_result_preview(panel, frame, QPixmap.fromImage(image))
    panel.preview_outputs_bar.set_preview_outputs(_build_preview_output_items(panel, ("binary",)))
    tile = panel.preview_outputs_bar.result_tiles()[0]
    provider = CVResultProvider(window)
    observation, value = checked(provider.targets_at(tile.mapToGlobal(tile.rect().center()), "surface", tile)[0])
    assert value["run_id"] == "actual-native-job"
    assert value["outputs"][0]["kind"] == "mask"
    assert value["outputs"][0]["port_key"] == "binary"
    actions = provider.observation_actions(observation)
    panel.preview_outputs_bar.set_preview_outputs(())
    with pytest.raises(ValueError):
        actions.refresh()


def test_variant_row_navigation_never_invokes_owner_selection_or_execution(run_surface):
    provider, lab, first, second, _ = run_surface
    observation = provider._candidate(lab.table.model().index(0, 0), "surface", "variant_run").snapshot()
    actions = provider.observation_actions(observation)
    called = []
    lab.table.itemSelectionChanged.connect(lambda: called.append(True))
    actions.reveal()
    assert not called
    assert actions.refresh().target == observation.target
    lab.runs.remove(first)
    with pytest.raises(ValueError):
        actions.refresh()


def test_graph_entity_refresh_allows_new_revision_but_rejects_project_generation(qtbot):
    from screen_selector.cv.pipeline.method_graph_ui.host_widget import AdvancedCVMethodFlowHost
    from screen_selector.cv.context_feedback.provider import CVAuthoringContextProvider
    from screen_selector.cv.pipeline.spec_identity import CVSpecRevision

    host = AdvancedCVMethodFlowHost()
    window = window_for(qtbot, host)
    window.cv_panel_widget = SimpleNamespace(pipeline_editor=SimpleNamespace(graph_host=host))
    provider = CVAuthoringContextProvider(window)
    node = host._committed_graph_spec.nodes[0]
    host.graph_view.select_node(node.id)
    observation = provider._candidate("graph", host, ("step", node.id, "", ""), "surface", "graph").snapshot()
    actions = provider.observation_actions(observation)
    old = host._committed_graph_spec.revision
    host._committed_graph_spec.revision = CVSpecRevision(semantic=old.semantic + 1, layout=old.layout)
    actions.reveal()
    fresh = actions.refresh()
    assert fresh.id != observation.id and fresh.target.key == observation.target.key
    assert fresh.target.revision != observation.target.revision
    window.canvas_controller._project_generation += 1
    with pytest.raises(ValueError):
        actions.reveal()


@pytest.mark.parametrize("exact", [True, False])
def test_saved_owner_restore_preserves_native_run_only_for_exact_saved_outputs(qtbot, monkeypatch, exact):
    import numpy as np
    from PySide6.QtCore import QRectF
    from screen_selector.cv.history import integration
    from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec, serialize_pipeline_spec
    from screen_selector.shared.selection_context import SelectionContextToken
    from test_cv_history_selection_sync import _panel
    from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
    from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot, LocalCVPanelSettingsPort

    panel = _panel(qtbot)
    controller = panel.mw.canvas_controller
    controller.data_manager = SimpleNamespace(current_project_id="project-1", current_project_dir="",
                                              current_artifact_root_rel="", current_manifest_index=None)
    controller._project_generation = 1
    spec = PipelineSpec(steps=[StepSpec(id="native-saved-step", type="canny")])
    settings = LocalCVPanelSettingsPort(initial_parameters={"cv": {"app_mode": "general"}})
    recipe = DefaultCVPanelRecipePort().capture(
        panel=SimpleNamespace(settings_manager=settings.parameter_store),
        input_snapshot=CVPanelInputSnapshot(image=np.zeros((16, 16, 3), dtype=np.uint8), rect=(0, 0, 16, 16),
                                          canonical_source_ref="source", source_revision=1, context_revision=1),
        mode="Pipeline", ui_mode="pipeline_linear", params={},
        pipeline_json=json.dumps(serialize_pipeline_spec(spec)), method_flow_json="", settings_snapshot={},
        recipe_id="saved-recipe", presentation=False)
    context = SelectionContextToken(project_ref="project-1", element_id="area-1")
    metadata = {"run_id": "native-saved-run", "config_snapshot": {
        "linear_pipeline_spec": serialize_pipeline_spec(spec),
        "execution_recipe_graph": recipe.to_dict(),
        "metadata": {"selection_context": context.to_dict()}}, "assets": []}
    workspace = SimpleNamespace(set_spec=lambda value, silent=False: None, select_runtime_mode=lambda value: None,
                                refresh_runtime_previews=lambda: None, get_spec=lambda: spec,
                                get_graph_spec=lambda: None, get_runtime_mode_key=lambda: "pipeline_linear")
    panel.pipeline_editor = workspace
    image = QImage(16, 16, QImage.Format.Format_RGB888)
    image.fill(0)
    saved_trace = [{"id": "native-saved-step", "qimg": image}]
    monkeypatch.setattr("screen_selector.selector.persistence.project_cv_store.build_cv_entry_projections_for_element",
                        lambda **kwargs: [SimpleNamespace(cv_metadata=metadata)])
    monkeypatch.setattr(integration, "set_current_algo_mode", lambda *a: True)
    monkeypatch.setattr(integration, "_load_saved_step_preview_trace", lambda value: saved_trace if exact else [])
    monkeypatch.setattr(integration, "_load_saved_mask", lambda value: None)
    monkeypatch.setattr("screen_selector.cv.utils.roi.get_selected_roi",
                        lambda value: (np.zeros((16, 16, 3), dtype=np.uint8), QRectF(0, 0, 16, 16)))
    reruns = []

    def rerun(owner, roi, specification, force_save=False):
        reruns.append(True)
        owner._pipeline_step_previews = saved_trace
        return SimpleNamespace(mask=None, contours=None, detections=None, elements=None, text=None,
                               preview_qimg=image, metrics_with_status=lambda: {})

    monkeypatch.setattr("screen_selector.cv.pipeline.facade.run_pipeline_frame", rerun)
    assert integration._restore_persisted_pipeline_result(panel, "area-1", context, allow_stale=False)
    assert reruns == ([] if exact else [True])
    if exact:
        assert panel._result_publication.run_id == "native-saved-run"
        assert panel._result_publication.run_kind == "saved_run"
        assert panel._result_publication_trace is panel._pipeline_step_previews
    else:
        assert panel._result_publication is None


def test_saved_step_owner_roundtrip_keeps_native_step_id(qtbot, monkeypatch):
    from screen_selector.cv.results import cv_saver
    from screen_selector.cv.history.integration import _load_saved_step_preview_trace

    image = QImage(8, 8, QImage.Format.Format_RGB888)
    image.fill(0)
    produced = []

    def write(*args, **kwargs):
        produced.append(kwargs["metadata"])
        return SimpleNamespace(envelope=object(), artifact_ref="steps/one.png", path="owned-existing.png")

    monkeypatch.setattr(cv_saver, "write_png_output", write)
    cv_saver._write_pipeline_step_preview_assets(
        SimpleNamespace(_pipeline_step_previews=[{"id": "native-stage", "qimg": image}]),
        artifact_store=object(), layout=SimpleNamespace(extra_dir_ref="extra"), source_image_ref="source.png",
        write_report=SimpleNamespace(add_artifact=lambda *a, **k: None, warn=lambda *a, **k: pytest.fail("write failed")))
    monkeypatch.setattr("screen_selector.cv.image_artifacts.qt.load_qimage", lambda path: image)
    restored = _load_saved_step_preview_trace({"assets": [
        {"kind": "pipeline_step_preview", "path": "owned-existing.png", "metadata": produced[0]}]})
    assert restored[0]["id"] == "native-stage"
