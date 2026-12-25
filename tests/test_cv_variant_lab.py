from types import SimpleNamespace
import copy

import numpy as np
import pytest

from screen_selector.cv.pipeline.models import PipelineSpec, new_step, serialize_pipeline_spec
from screen_selector.cv.pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec
from screen_selector.cv.variant_lab.contracts import CVFrozenInput, CVVariantCase, CVVariantStudy
from screen_selector.cv.variant_lab.execution import execute_case, compare_runs, preflight_case
from screen_selector.cv.variant_lab.persistence import build_library, validate_library, restore_study
from screen_selector.selector.persistence.cv_variant_artifacts import (
    write_cv_variant_project_artifact, load_cv_variant_project_artifact,
)
from project_core.storage import ArtifactStore


def _case(kind="linear"):
    spec = PipelineSpec(steps=[new_step("canny", {"threshold1": 40, "threshold2": 120, "blur": 3})])
    return CVVariantCase.capture("A", spec, pipeline_spec_to_graph_spec(spec), runtime_kind=kind)


def _input(size=(32, 48)):
    pixels = np.zeros((*size, 3), np.uint8)
    pixels[6:20, 8:27] = 230
    return CVFrozenInput.freeze(pixels, "control", provenance={"rect": [5, 7, size[1], size[0]], "source_ref": "fixture"})


@pytest.mark.parametrize("kind", ["linear", "graph"])
def test_frozen_execution_artifacts_reopen_and_save_as_are_exact(tmp_path, kind):
    case, value = _case(kind), _input()
    mutable = case.linear_spec()
    mutable.steps[0].params["threshold1"] = 250
    assert case.linear_spec().steps[0].params["threshold1"] == 40
    assert not value.image().flags.writeable
    run = execute_case(case, value)
    assert run.state == "completed", run.error
    assert run.trace
    study = CVVariantStudy(project_id="p").with_case(case).with_input(value)
    payload = build_library(study, [run])
    for name in ("original", "save_as"):
        directory = tmp_path / name
        store = ArtifactStore(directory / "artifacts")
        ref = write_cv_variant_project_artifact(artifact_store=store, library_payload=payload, project_id="p")
        # Saving the same frozen blobs again reuses verified bytes.
        write_cv_variant_project_artifact(artifact_store=store, library_payload=payload, project_id="p")
        restored = load_cv_variant_project_artifact(project_payload={"project_info": {"project_id": "p"}, "cv_variant_library": ref},
                                                   project_dir=str(directory), artifact_root_rel="artifacts")
        assert not restored.error, restored.error
        decoded, codec = validate_library(restored.payload)
        reopened, runs, _fragments = restore_study(decoded["studies"][0], codec)
        assert reopened.inputs[0].pixels == value.pixels
        assert reopened.cases[0].spec_digest == case.spec_digest
        assert runs[0].compiled_digest == run.compiled_digest
        np.testing.assert_array_equal(runs[0].frame.mask, run.frame.mask)
        payload = restored.payload
    one = next((directory / "artifacts").rglob("*.bin"))
    one.write_bytes(b"corrupt")
    broken = load_cv_variant_project_artifact(project_payload={"project_info": {"project_id": "p"}, "cv_variant_library": ref},
                                              project_dir=str(directory), artifact_root_rel="artifacts")
    assert broken.error


def test_comparison_rejects_different_inputs_and_unsupported_execution():
    case, value = _case(), _input()
    first = execute_case(case, value)
    second = execute_case(case.duplicate("B"), value)
    comparison = compare_runs(first, second, "mask")
    assert comparison.comparable, comparison.reason
    assert comparison.changed_values == 0
    second.input_digest = "different"
    assert not compare_runs(first, second, "mask").comparable
    spec = PipelineSpec(steps=[new_step("tesseract")])
    with pytest.raises(ValueError):
        candidate = CVVariantCase.capture("unsupported", spec, pipeline_spec_to_graph_spec(spec))
        preflight_case(candidate)
    # A compressed preview cannot allocate outside the geometry budget on reopen.
    import struct
    from screen_selector.cv.variant_lab.persistence import StudyCodec
    codec = StudyCodec()
    large_header = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", 100000, 100000) + bytes(9)
    with pytest.raises(ValueError, match="geometry budget"):
        codec.decode({"$qimage": codec.blob(large_header)})


def test_fragment_copy_uses_new_ids_and_validates_boundary_before_commit():
    from screen_selector.cv.variant_lab.fragments import capture_fragment, prepare_graph_fragment
    case = _case("graph")
    graph = case.graph_spec()
    method = next(node for node in graph.nodes if node.node_type == "canny")
    fake = SimpleNamespace(graph_host=SimpleNamespace(graph_view=SimpleNamespace(get_selected_node_ids=lambda: [method.id])))
    fragment = capture_fragment(fake, case)
    assert fragment["boundary_ports"]
    target = _case("graph").graph_spec()
    before = copy.deepcopy(target)
    def bind(boundary, choices):
        wanted = "source_image" if boundary["direction"] == "input" else "result_output"
        node = next(node for node in target.nodes if node.node_type == wanted)
        return next((n, p) for n, p, _label in choices if n == node.id)
    candidate = prepare_graph_fragment(target, fragment, bind)
    assert target == before
    assert len(candidate.nodes) > len(target.nodes)
    assert {n.id for n in candidate.nodes} - {n.id for n in target.nodes}
    second = prepare_graph_fragment(target, fragment, bind)
    assert {n.id for n in candidate.nodes} - {n.id for n in target.nodes} != {n.id for n in second.nodes} - {n.id for n in target.nodes}
    with pytest.raises(ValueError, match="cancelled"):
        prepare_graph_fragment(target, fragment, lambda *_args: None)
    assert target == before


class _Settings:
    def __init__(self):
        self.values = {"cv.app_mode": "general"}
        self.writes = []

    def get_setting(self, key, default=None, expected_type=None):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value
        self.writes.append(key)
        return True

    def get_all_settings(self):
        return dict(self.values)


class _Manager:
    def __init__(self):
        self.current_project_id = "p"
        self.state = {"payload": None, "error": ""}
        self.saves = 0

    def get_current_cv_variant_library_state(self):
        return copy.deepcopy(self.state)

    def set_current_cv_variant_library_state(self, **values):
        self.state = copy.deepcopy(values)

    def trigger_auto_save(self):
        self.saves += 1


@pytest.fixture
def workspace(qtbot):
    from PySide6.QtWidgets import QWidget, QVBoxLayout, QScrollArea
    from screen_selector.cv.pipeline.method_graph_ui.workspace import CVMethodFlowWorkspace
    panel = QWidget()
    panel.mw = SimpleNamespace(settings_manager=_Settings(), data_manager=_Manager())
    panel.result_ready = SimpleNamespace(connect=lambda *_args: None)
    panel._auto_tune_prompt_mode = "off"
    panel._auto_tune_prompt_text = ""
    panel._auto_tune_prompt_revision = 0
    view = CVMethodFlowWorkspace(panel)
    panel.pipeline_editor = view
    view.set_spec(_case().linear_spec())
    scroll = QScrollArea(panel)
    scroll.setWidgetResizable(True)
    scroll.setWidget(view)
    QVBoxLayout(panel).addWidget(scroll)
    panel.resize(1250, 900)
    panel.show()
    qtbot.addWidget(panel)
    qtbot.addWidget(view)
    yield view
    view.close()


def test_existing_editor_variant_preview_queue_save_reopen_and_late_dialog(qtbot, workspace):
    from PySide6.QtCore import Qt
    from screen_selector.cv.pipeline.ui.step_settings_dialog import StepSettingsDialog
    lab = workspace.variant_lab
    ordinary = serialize_pipeline_spec(workspace.get_spec())
    qtbot.mouseClick(lab.toggle, Qt.MouseButton.LeftButton)
    assert workspace.variant_scope.active
    qtbot.waitUntil(lambda: lab.duplicate_button.width() > 10)
    lab.add_input(_input())
    lab.add_input(_input((24, 36)))
    old_step = workspace.get_spec().steps[0]
    dialog = StepSettingsDialog(workspace.linear_editor, old_step)
    qtbot.addWidget(dialog)
    settings = workspace._panel.mw.settings_manager
    writes_before = len(settings.writes)
    qtbot.mouseClick(lab.duplicate_button, Qt.MouseButton.LeftButton)
    assert len(lab.study.cases) == 2, lab.status.text()
    dialog._on_numeric_value_committed("threshold1", 249)
    assert workspace.get_spec().steps[0].params["threshold1"] == 40
    workspace.linear_editor._on_step_param_changed(workspace.get_spec().steps[0].id, "threshold1", 90)
    assert lab.selected_case().linear_spec().steps[0].params["threshold1"] == 90
    assert len(settings.writes) == writes_before
    qtbot.mouseClick(lab.run_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: len(lab.runs) == 4 and not lab._jobs.is_running and not lab._queue, timeout=15000)
    assert all(run.state == "completed" for run in lab.runs)
    assert any(material.image is not None for stage in workspace.linear_editor.step_previews.stages for material in stage.materials)
    qtbot.mouseClick(lab.save_button, Qt.MouseButton.LeftButton)
    assert workspace._panel.mw.data_manager.saves == 1
    decoded, codec = validate_library(workspace._panel.mw.data_manager.state["payload"])
    reopened, runs, _fragments = restore_study(decoded["studies"][0], codec)
    assert len(reopened.cases) == 2 and len(runs) == 4
    qtbot.mouseClick(lab.toggle, Qt.MouseButton.LeftButton)
    assert not workspace.variant_scope.active
    assert serialize_pipeline_spec(workspace.get_spec())["steps"] == ordinary["steps"]


def test_cancel_and_project_switch_do_not_publish_old_preview(qtbot, workspace, monkeypatch):
    import time
    from screen_selector.cv.variant_lab import widget
    lab = workspace.variant_lab
    lab.enable()
    lab.add_input(_input())
    def waiting(_case, _value, *, checkpoint):
        while True:
            checkpoint()
            time.sleep(0.002)
    monkeypatch.setattr(widget, "execute_case", waiting)
    lab.run_preview()
    lab.cancel()
    qtbot.waitUntil(lambda: not lab._jobs.is_running, timeout=3000)
    assert lab.runs[0].state == "cancelled"
    lab.run_preview()
    workspace._panel.mw.data_manager.current_project_id = "new-project"
    lab._check_project()
    qtbot.waitUntil(lambda: not lab._jobs.is_running, timeout=3000)
    assert lab.study is None and lab.runs == []
    assert not workspace.variant_scope.active


def test_frozen_canvas_inputs_have_independent_geometry_and_preserve_other_panes(qtbot, workspace):
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtGui import QImage, QColor
    from PySide6.QtWidgets import QScrollArea
    from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
    from screen_selector.selector.ui.canvas.workspace import CanvasPaneWidget, CanvasWorkspaceWidget
    from screen_selector.selector.application.canvas.presentations.controller import (CanvasPresentationController)
    from screen_selector.selector.application.canvas.presentations.comparison_service import (CanvasComparisonService)
    from screen_selector.selector.domain.image_source import CanvasImageSource
    from screen_selector.cv.variant_lab.canvas import show_variant_material
    authoring = workspace
    class Canonical(QObject):
        source_image_changed = Signal(object)
    canonical = Canonical()
    image = QImage(48, 32, QImage.Format.Format_RGBA8888)
    image.fill(QColor(220, 10, 10))
    canonical.image_source = CanvasImageSource.from_qimage(image, source_ref="fixture")
    canonical.source_revision, canonical.context_revision = 2, 3
    def pane(pane_id, label):
        view = CanvasWidgetView()
        view.apply_source_projection(canonical.image_source, canonical.image_source.context, source_revision=2, context_revision=3)
        scroll = QScrollArea()
        scroll.setWidget(view)
        return CanvasPaneWidget(pane_id=pane_id, canvas_view=view, scroll_area=scroll, label=label)
    workspace = CanvasWorkspaceWidget(primary_pane=pane("primary", "A"))
    workspace.set_pane_factory(pane)
    controller = CanvasPresentationController(canvas_controller=canonical, workspace=workspace)
    workspace.set_grid_2x2_layout()
    qtbot.addWidget(workspace)
    panel = SimpleNamespace(mw=SimpleNamespace(canvas_controller=canonical, canvas_comparison_service=CanvasComparisonService(
        workspace=workspace, presentation_controller=controller)))
    before = {p.pane_id: controller.assignment(p.pane_id) for p in workspace.panes()}
    for shape in ((24, 36), (45, 72)):
        value = _input(shape)
        spec = show_variant_material(panel, value, value.image(), pane_id="view_b", label="B", case_id="c", run_id="r", channel="image")
        frame = controller.frame(spec.presentation_id)
        assert frame.status.value == "ready", frame.issues
        assert frame.geometry == (shape[1], shape[0])
        assert not frame.canvas_interaction_eligible
        view = workspace.pane("view_b").canvas_view
        assert view._raster_surface.inspection_active
        assert (view.visible_display_image().width(), view.visible_display_image().height()) == (shape[1], shape[0])
        assert (view.base_image.width(), view.base_image.height()) == (48, 32)
        assert (view.sizeHint().width(), view.sizeHint().height()) == (shape[1], shape[0])
        for pane_id, presentation_id in before.items():
            if pane_id != "view_b":
                assert controller.assignment(pane_id) == presentation_id
    assert workspace.layout_mode == "grid_2x2"
    controller.assign("view_b", "source")
    assert not workspace.pane("view_b").canvas_view._raster_surface.inspection_active
    authoring._panel.mw.canvas_controller = canonical
    authoring._panel.mw.canvas_workspace = workspace
    authoring._panel.mw.canvas_presentation_controller = controller
    authoring._panel.mw.canvas_comparison_service = panel.mw.canvas_comparison_service
    lab = authoring.variant_lab
    lab.enable()
    value = _input()
    lab.add_input(value)
    for pane_id in ("view_b", "view_c"):
        lab._show_material(value, value.image(), pane_id=pane_id, label="case", case_id=lab.selected_case().case_id, run_id="run", channel="image")
    controller.assign("view_c", "source")  # An independent user assignment wins.
    lab.scope.leave()
    assert controller.assignment("view_b") == controller.assignment("view_c") == "source"
    assert not lab._owned_presentations
    assert workspace.layout_mode == "grid_2x2"


@pytest.mark.parametrize("kind", ["single", "linear", "graph"])
def test_existing_workspace_three_entry_schemes_two_inputs_and_apply_route(qtbot, workspace, kind):
    from PySide6.QtWidgets import QComboBox
    from screen_selector.cv.panel.constants import MODE_KEY_ROLE, UI_MODE_SINGLE_METHOD, UI_MODE_PIPELINE_LINEAR, UI_MODE_PIPELINE_GRAPH
    from screen_selector.cv.methods.core.registry import get_method_by_step_type
    from screen_selector.cv.variant_lab.launcher import open_variant_lab
    from screen_selector.selector.ui.cv_panel import CVPanel
    from screen_selector.cv.panel.params import request_auto_recalculate_result, run_auto_recalculate_result
    from screen_selector.cv.panel.apply_handler import execute_apply
    panel, lab = workspace._panel, workspace.variant_lab
    panel.mode_box = QComboBox(panel)
    for key in (UI_MODE_SINGLE_METHOD, UI_MODE_PIPELINE_LINEAR, UI_MODE_PIPELINE_GRAPH):
        panel.mode_box.addItem(key)
        panel.mode_box.setItemData(panel.mode_box.count() - 1, key, MODE_KEY_ROLE)
    panel.mode_box.setCurrentIndex(("single", "linear", "graph").index(kind))
    panel.single_method_box = QComboBox(panel)
    panel.single_method_box.addItem("Canny")
    panel.single_method_box.setItemData(0, get_method_by_step_type("canny").name, MODE_KEY_ROLE)
    panel.method_params_editor = SimpleNamespace(get_params=lambda: {"threshold1": 60, "threshold2": 130})
    panel.prepare_context_sensitive_operation = lambda *_args: pytest.fail("Canonical input must not be prepared by a lab Apply")
    if kind == "graph":
        workspace.select_runtime_mode(UI_MODE_PIPELINE_GRAPH)
    assert open_variant_lab(panel) is lab
    if kind == "graph":
        assert lab.selected_case().runtime_kind == "graph"
        assert workspace.graph_group.isVisible() and workspace.linear_group.isHidden()
    lab.add_input(_input())
    lab.add_input(_input((28, 40)))
    assert not request_auto_recalculate_result(panel)
    assert not run_auto_recalculate_result(panel)
    assert not lab._jobs.is_running
    CVPanel.apply(panel)
    qtbot.waitUntil(lambda: len(lab.runs) == 1 and not lab._jobs.is_running, timeout=10000)
    assert lab.runs[0].state == "completed"
    selected = lab.selected_case()
    if kind == "graph":
        graph = workspace.get_graph_spec()
        node = next(n for n in graph.nodes if n.node_type == "canny")
        node.params["threshold1"] = 180
        workspace.graph_host.import_graph_spec(graph, mutation_origin="test", mutation_operation="change_variant")
        workspace._on_graph_changed()
    else:
        step = workspace.get_spec().steps[0]
        workspace.linear_editor._on_step_param_changed(step.id, "threshold1", 180)
    execute_apply(panel)
    qtbot.waitUntil(lambda: len(lab.runs) == 2 and not lab._jobs.is_running, timeout=10000)
    assert lab.runs[0].case_snapshot["linear_json"] == selected.linear_json
    assert lab.runs[0].case_digest != lab.runs[1].case_digest
    lab.run_all()
    expected = 2 + len(lab.study.cases) * 2
    qtbot.waitUntil(lambda: len(lab.runs) == expected and not lab._jobs.is_running and not lab._queue, timeout=15000)
    assert all(run.state == "completed" for run in lab.runs)
    lab.save_study()
    payload, codec = validate_library(panel.mw.data_manager.state["payload"])
    restored, runs, _fragments = restore_study(payload["studies"][0], codec)
    assert len(restored.inputs) == 2 and len(runs) == expected
    assert runs[0].case_digest != runs[1].case_digest


def test_ablation_and_linear_fragment_preserve_executable_typed_boundaries(workspace):
    from screen_selector.cv.variant_lab.execution import ablate_case
    from screen_selector.cv.variant_lab.fragments import capture_fragment, prepare_linear_fragment
    spec = PipelineSpec(steps=[new_step("canny"), new_step("morph", {"close_k": 3}), new_step("morph", {"open_k": 3})])
    case = CVVariantCase.capture("morphology", spec, pipeline_spec_to_graph_spec(spec))
    for omitted in ((spec.steps[1].id,), (spec.steps[2].id,), (spec.steps[1].id, spec.steps[2].id)):
        changed = ablate_case(case, omitted, "ablation")
        assert len(changed.linear_spec().steps) == 3 - len(omitted)
        assert execute_case(changed, _input()).state == "completed"
    with pytest.raises(ValueError, match="bypassed"):
        ablate_case(case, (spec.steps[0].id,), "invalid")
    fragment = capture_fragment(SimpleNamespace(linear_editor=SimpleNamespace(_get_selected_step=lambda: spec.steps[1])), case)
    inserted = prepare_linear_fragment(spec, fragment)
    assert len(spec.steps) == 3 and len(inserted.steps) == 4
    assert inserted.steps[-1].id not in {step.id for step in spec.steps}
    graph = case.graph_spec()
    # The middle mask-to-mask node has one unambiguous typed boundary.
    graph_case = CVVariantCase.capture("graph", spec, graph, runtime_kind="graph")
    changed = ablate_case(graph_case, (spec.steps[1].id,), "graph bypass")
    assert len(changed.graph_spec().nodes) == len(graph.nodes) - 1
    assert execute_case(changed, _input()).state == "completed"
    workspace.set_spec(spec)
    ordinary = serialize_pipeline_spec(workspace.get_spec())
    lab = workspace.variant_lab
    lab.enable()
    workspace.linear_editor.steps_list.setCurrentRow(1)
    lab.save_fragment()
    from screen_selector.cv.variant_lab.fragments import insert_fragment
    insert_fragment(workspace, lab.fragments[0])
    assert len(workspace.get_spec().steps) == 4
    workspace.linear_editor.steps_list.setCurrentRow(1)
    lab.ablate_selected()
    assert len(lab.study.cases) == 2
    lab.apply_selected()
    assert not lab.scope.active
    lab.undo_apply()
    assert serialize_pipeline_spec(workspace.get_spec())["steps"] == ordinary["steps"]


def test_personal_pane_import_captures_upstream_and_distinguishes_draft():
    from screen_selector.cv.variant_lab.presentation_import import capture_presentation_case
    from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
    from screen_selector.cv.result_store.execution_recipe import CVExecutionRecipeBuilder, CVExecutionRecipeInput, CVExecutionLineage
    from screen_selector.cv.methods.core.registry import get_method_by_step_type
    from screen_selector.selector.domain.presentation_processing import PresentationProcessingState
    spec = _case().linear_spec()
    builder = CVExecutionRecipeBuilder(descriptor_resolver=lambda key: get_method_by_step_type(key).get_descriptor(),
                                      params_normalizer=lambda _key, params: dict(params))
    recipe = builder.build_linear(recipe_id="applied", cv_mode="general", lineage=CVExecutionLineage("fixture", 2, 3),
                                  input_contract=CVExecutionRecipeInput("input", "canonical_source", "image", "fixture", 2, 3),
                                  steps=[{"method_key": "canny", "params": {"threshold1": 40, "threshold2": 120}}], presentation=True)
    spec.steps[0].params["threshold1"] = 190
    state = PresentationProcessingState(input_presentation_id="source", draft_recipe={"ui_mode": "pipeline_linear", "pipeline": serialize_pipeline_spec(spec)},
                                        last_applied_recipe=recipe.to_dict(), applied_recipe_hash=recipe.recipe_hash)
    image = _input().image().copy()
    source = CVPanelInputSnapshot(image, (0, 0, 48, 32), "fixture", 2, 3)
    main_window = SimpleNamespace(canvas_presentation_controller=SimpleNamespace(assignment=lambda _: "processed", spec=lambda _: SimpleNamespace(label="pane")),
                                  presentation_processing_controller=SimpleNamespace(processing_state=lambda _: state, input_snapshot=lambda _: source))
    applied, frozen = capture_presentation_case(main_window, pane_id="view_b")
    draft, second = capture_presentation_case(main_window, pane_id="view_b", draft=True)
    assert applied.linear_spec().steps[0].params["threshold1"] == 40
    assert draft.linear_spec().steps[0].params["threshold1"] == 190
    assert "applied_snapshot" in applied.change_json and "draft_unrun" in draft.change_json
    image[:] = 255
    assert frozen.pixels == second.pixels == _input().pixels


def test_main_cv_panel_empty_project_opens_embedded_lab_and_runs_demos(qtbot):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtWidgets import QApplication, QLabel, QScrollArea, QTabWidget, QWidget, QVBoxLayout
    from screen_selector.selector.ui.cv_panel import CVPanel
    from screen_selector.selector.application.cv_delivery_state import CVDeliveryState
    from screen_selector.cv.panel.constants import MODE_KEY_ROLE, UI_MODE_SINGLE_METHOD, set_current_algo_ui_mode
    from screen_selector.selector.domain.canvas_presentation import CanvasPresentationKind
    from screen_selector.selector.ui.image_inspection.presentation_processing_stack import PresentationProcessingStack
    from screen_selector.selector.ui.canvas.workspace.duplicate_settings_widget import CanvasPaneSettingsDialog
    from ui_common.scroll_area import install_scroll_area_content_guard
    parent = QWidget()
    parent.settings_manager, parent.data_manager = _Settings(), _Manager()
    parent.data_manager.cv_delivery_state = CVDeliveryState(parent)
    dirty_calls = []
    parent.mark_dirty = lambda: dirty_calls.append(True)
    qtbot.addWidget(parent)
    panel = CVPanel(parent)
    parent.cv_panel_widget = panel
    parent.capture_tabs = QTabWidget(parent)
    parent.cv_panel_scroll = QScrollArea(parent.capture_tabs)
    parent.cv_panel_scroll.setWidgetResizable(True)
    parent.cv_panel_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    parent.cv_panel_scroll.setWidget(panel)
    install_scroll_area_content_guard(parent.cv_panel_scroll, panel)
    parent.capture_tabs.addTab(parent.cv_panel_scroll, "Компьютерное зрение")
    other_tab = QWidget(parent.capture_tabs)
    parent.capture_tabs.addTab(other_tab, "Capture")
    QVBoxLayout(parent).addWidget(parent.capture_tabs)
    parent.resize(1280, 960)
    parent.show()
    qtbot.addWidget(panel)
    bar = panel.cv_delivery_bar
    panel.secondary_controls_group.setExpanded(True)
    parent.cv_panel_scroll.ensureWidgetVisible(bar)
    qtbot.waitUntil(bar.code.isVisible)
    assert bar.code.isEnabled() and bar.parameters.isEnabled()
    qtbot.mouseClick(bar.code, Qt.MouseButton.LeftButton, pos=QPoint(8, bar.code.height() // 2))
    assert parent.data_manager.cv_delivery_state.profile.mode == "code"
    qtbot.mouseClick(bar.parameters, Qt.MouseButton.LeftButton, pos=QPoint(8, bar.parameters.height() // 2))
    assert parent.data_manager.cv_delivery_state.profile.mode == "parameters"
    assert len(dirty_calls) == parent.data_manager.saves == 2
    assert panel.last_roi is None
    set_current_algo_ui_mode(panel, UI_MODE_SINGLE_METHOD)
    panel.single_method_box.setCurrentIndex(panel.single_method_box.findData("Edges", MODE_KEY_ROLE))
    assert panel.variant_lab_button.isEnabled()
    assert panel.variant_lab_button.isVisible()
    qtbot.mouseClick(panel.variant_lab_button, Qt.MouseButton.LeftButton)
    lab = panel.pipeline_editor.variant_lab
    assert lab.scope.active and lab.isVisible()
    assert lab.minimumSizeHint().width() <= 560
    for index in (0, 1):
        lab.demo_box.setCurrentIndex(index)
        lab.add_selected_demo()
    lab.run_preview()
    qtbot.waitUntil(lambda: bool(lab.runs) and not lab._jobs.is_running, timeout=15000)
    assert lab.runs[-1].state == "completed", lab.runs[-1].error
    assert panel.last_roi is None
    assert len(lab.study.inputs) == 2

    parent.resize(760, 940)
    QApplication.processEvents()
    parent.cv_panel_scroll.ensureWidgetVisible(bar)
    for control in (bar.label, bar.parameters, bar.code, bar.open_button):
        position = control.mapTo(parent.cv_panel_scroll.viewport(), QPoint(0, 0))
        assert parent.cv_panel_scroll.viewport().rect().contains(position)
        assert parent.cv_panel_scroll.viewport().rect().contains(position + control.rect().bottomRight())
    # Diagnostics must stay in their own layout, without covering the project switch.
    assert panel.childAt(bar.label.mapTo(panel, bar.label.rect().center())) is bar.label
    stage = panel.pipeline_stage_scroll
    # Responsive columns may fit without horizontal overflow.  Both actions must
    # remain reachable, including when the editor does need a scrollbar.
    if stage.horizontalScrollBar().maximum() > 0:
        assert stage.horizontalScrollBar().isVisible()
    stage.ensureWidgetVisible(lab.run_button, 0, 0)
    assert stage.viewport().rect().contains(lab.run_button.mapTo(stage.viewport(), lab.run_button.rect().center()))
    stage.ensureWidgetVisible(lab.preview_button, 0, 0)
    assert stage.viewport().rect().contains(lab.preview_button.mapTo(stage.viewport(), QPoint(0, 0)))

    # The pane settings button must return to the composition root's actual CV
    # panel and ROI tab; a second personal editor cannot edit a frozen result.
    case_id, input_id = lab.selected_case().case_id, lab.study.inputs[0].input_id
    spec = SimpleNamespace(kind=CanvasPresentationKind.FROZEN_INSPECTION,
                           presentation_id="inspection", label="Variant",
                           provenance={"study_id": lab.study.study_id, "case_id": case_id, "input_id": input_id})
    presentations = SimpleNamespace(assignment=lambda _pane: "inspection", spec=lambda _id: spec,
                                    specs=lambda: (spec,), frame=lambda _id: None)
    holder = SimpleNamespace(_main_window=parent, _presentations=presentations, status_label=QLabel(parent))
    processing = SimpleNamespace(
        can_configure_pane=lambda _pane: True,
        configure_pane=lambda pane: PresentationProcessingStack.configure_pane(holder, pane),
    )
    pane = SimpleNamespace(title_label=QLabel("B"), presentation_display_mode="result", linked=False)
    canvas = SimpleNamespace(pane=lambda _id: pane, PRIMARY_PANE_ID="primary", crop_source_mode_for=lambda _id: "active_pane")
    dialog = CanvasPaneSettingsDialog(pane_id="view_b", workspace=canvas, presentation_controller=presentations,
                                      processing_widget=processing, parent=parent)
    qtbot.addWidget(dialog)
    parent.capture_tabs.setCurrentWidget(other_tab)
    dialog.tabs.setCurrentWidget(dialog.processing_page)
    dialog.show()
    qtbot.mouseClick(dialog.processing_create_button, Qt.MouseButton.LeftButton)
    assert parent.capture_tabs.currentWidget() is parent.cv_panel_scroll
    assert parent.cv_panel_widget.pipeline_editor.variant_lab is lab
    assert lab.selected_case().case_id == case_id and lab.selected_input().input_id == input_id
    assert lab.isVisible() and not dialog.isVisible()
    panel.close()
    assert not lab.scope.active and not lab._jobs.is_running
