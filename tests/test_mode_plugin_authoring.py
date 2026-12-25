"""External facades use real Selector history and CV draft mutation owners."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QWidget

from mode_plugins.api import PluginSpec, ProcessingPolicy
from mode_plugins.catalog import PluginRegistry
from mode_plugins.owner_adapter import owner_service
from screen_selector.cv.panel.presentation_pipeline_editor import PresentationPipelineEditor
from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
from screen_selector.cv.pipeline.artifact_repository import NamedPipelineRepository, NamedPipelineRepositoryError
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.panel.constants import (
    MODE_KEY_ROLE, UI_MODE_NO_PROCESSING, UI_MODE_PIPELINE_LINEAR,
    get_current_algo_ui_mode, set_current_algo_mode,
)
from screen_selector.cv.panel.params import explicit_parameter_edit
from tests.test_ai_agent_element_commands import commands as commands_fixture
from tests.test_ai_agent_canvas_frames import frame_owner as frame_owner_fixture, _source


commands = commands_fixture
frame_owner = frame_owner_fixture


@pytest.fixture
def ports(commands, frame_owner, monkeypatch, qtbot):
    registry = PluginRegistry((
        PluginSpec(id="test.gui", mode="gui_automation", title="GUI"),
        PluginSpec(id="test.context", mode="gui_automation", context="focused", title="Focused",
                   policy=ProcessingPolicy(allowed_steps=frozenset({"canny", "adaptive_threshold"}))),
    ))
    monkeypatch.setattr("screen_selector.cv.extension_policy.get_registry", lambda: registry)
    commands.canvas.data_manager.current_project_id = "project-one"
    panel = QWidget()
    qtbot.addWidget(panel)
    panel.mw = SimpleNamespace(canvas_controller=commands.canvas)
    panel.execution_context = SimpleNamespace(method_catalog_mode="gui_automation", method_catalog_submode="focused")
    panel.context_ports = SimpleNamespace(jobs=None)
    panel.mode_box = QComboBox(panel)
    for value in (UI_MODE_NO_PROCESSING, UI_MODE_PIPELINE_LINEAR):
        panel.mode_box.addItem(value)
        panel.mode_box.setItemData(panel.mode_box.count() - 1, value, MODE_KEY_ROLE)
    panel.pipeline_editor = PresentationPipelineEditor(panel)
    panel.pipeline_editor.import_spec(PipelineSpec(cv_mode="gui_automation"))
    state = SimpleNamespace(active=True)

    def guard():
        if not state.active:
            raise RuntimeError("extension_context_inactive")

    return SimpleNamespace(
        panel=panel, state=state, guard=guard, canvas=commands.canvas,
        history=commands.history, source=frame_owner,
        selector=owner_service(panel, "selector.authoring", guard=guard),
        cv=owner_service(panel, "cv.authoring", guard=guard),
    )


def _regions():
    return [{"name": "Reviewed region", "purpose": "element", "shape": "rect",
             "markup_type": "OBJECT", "box": [0, 0, 3, 2]}]


def _pipeline():
    return {"steps": [{"id": "edges", "type": "canny", "params": {}}]}


def test_regions_use_canonical_full_pixels_and_one_history_entry(ports):
    snapshot = ports.selector.capture()
    assert snapshot["coordinates"] == "source_image_px"
    assert snapshot["image"].shape == (5, 7, 3)
    assert snapshot["image"][0, 0].tolist() == [40, 30, 120]
    assert not snapshot["image"].flags.writeable
    assert ports.selector.is_current(snapshot["snapshot_id"])
    original = set(ports.canvas.elements_cache)
    preview = ports.selector.preview_regions(snapshot["snapshot_id"], _regions())
    assert set(ports.canvas.elements_cache) == original
    assert ports.history.stack.count() == 0
    receipt = ports.selector.apply_regions(preview["token"])
    assert receipt["count"] == 1 and receipt["undo_available"]
    assert ports.history.stack.count() == 1
    assert not ports.selector.is_current(snapshot["snapshot_id"])
    assert ports.history.undo().ok
    assert set(ports.canvas.elements_cache) == original
    assert ports.history.redo().ok
    assert receipt["created_ids"][0] in ports.canvas.elements_cache
    with pytest.raises(ValueError, match="preview_expired"):
        ports.selector.apply_regions(preview["token"])


@pytest.mark.parametrize("change", ["source", "markup", "project", "context", "guard", "busy", "discard"])
def test_region_preview_rejects_stale_or_disabled_scope(ports, change):
    snapshot = ports.selector.capture()
    preview = ports.selector.preview_regions(snapshot["snapshot_id"], _regions())
    original = set(ports.canvas.elements_cache)
    if change == "source":
        ports.source.source = _source(frame_ref="changed")
    elif change == "markup":
        ports.canvas.elements_cache["2"].name = "changed"
    elif change == "project":
        ports.canvas.data_manager.current_project_id = "project-two"
    elif change == "context":
        ports.panel.execution_context.method_catalog_submode = "default"
    elif change == "guard":
        ports.state.active = False
    elif change == "busy":
        ports.panel.context_ports.jobs = SimpleNamespace(is_running=True)
    else:
        ports.selector.discard(preview["token"])
    with pytest.raises((ValueError, RuntimeError)):
        ports.selector.apply_regions(preview["token"])
    assert set(ports.canvas.elements_cache) == original
    assert ports.history.stack.count() == 0


def test_region_snapshot_cannot_be_reused_after_markup_edit(ports):
    snapshot = ports.selector.capture()
    ports.canvas.elements_cache["2"].name = "changed after capture"
    with pytest.raises(ValueError):
        ports.selector.preview_regions(snapshot["snapshot_id"], _regions())


def test_replaced_canvas_owner_invalidates_both_ports(ports):
    ports.panel.mw.canvas_controller = SimpleNamespace(data_manager=ports.canvas.data_manager)
    with pytest.raises(RuntimeError, match="owner_changed"):
        ports.selector.capture()
    with pytest.raises(RuntimeError, match="owner_changed"):
        ports.cv.preview_pipeline(_pipeline())


def test_pipeline_preview_applies_draft_without_execution(ports):
    assert {row["step_type"] for row in ports.cv.catalog()} == {"canny", "adaptive_threshold"}
    assert all(isinstance(row["parameters"], list) for row in ports.cv.catalog())
    before = ports.cv.pipeline()
    preview = ports.cv.preview_pipeline(_pipeline())
    assert ports.cv.pipeline() == before
    # The caller's preview copy cannot rewrite the owner-retained candidate.
    preview["pipeline"]["steps"][0]["type"] = "hsv_mask"
    receipt = ports.cv.apply_pipeline(preview["token"])
    assert receipt["changed"] and receipt["executed"] is False
    assert receipt["activated"] and receipt["processing_mode"] == UI_MODE_PIPELINE_LINEAR
    assert receipt["pipeline"]["steps"][0]["type"] == "canny"
    with pytest.raises(ValueError, match="preview_expired"):
        ports.cv.apply_pipeline(preview["token"])


def test_named_pipeline_publication_uses_recipe_owner_and_no_clobber(ports, tmp_path):
    ports.panel.pipeline_artifact_repository = NamedPipelineRepository(tmp_path / "named")
    ports.panel.context_ports.recipe = DefaultCVPanelRecipePort()
    preview = ports.cv.preview_pipeline(_pipeline())
    ports.cv.apply_pipeline(preview["token"])
    receipt = ports.cv.publish_pipeline("Reviewed edges")
    assert receipt["artifact_name"] == "Reviewed edges"
    assert receipt["spec_kind"] == "linear_pipeline"
    stored = ports.panel.pipeline_artifact_repository.load("Reviewed edges")
    assert stored == ports.panel.pipeline_editor.get_spec()
    with pytest.raises(NamedPipelineRepositoryError):
        ports.cv.publish_pipeline("Reviewed edges")


def test_real_main_panel_activates_linear_draft_and_cancels_auto_execution(
    commands, frame_owner, qtbot, monkeypatch,
):
    from tests.test_mode_plugin_panel import _real_panel
    parent, panel, _ = _real_panel(qtbot, monkeypatch, "default")
    parent.canvas_controller = commands.canvas
    commands.canvas.data_manager.current_project_id = "real-main-project"
    submitted = []

    def capture_dispatch(owner, **kwargs):
        submitted.append({"mode": get_current_algo_ui_mode(owner),
                          "pipeline": owner.pipeline_editor.get_spec(), **kwargs})

    monkeypatch.setattr("screen_selector.cv.panel.apply_handler.execute_apply", capture_dispatch)
    # Keep the real editor, mode/controller signals, auto-compute owner and Run
    # connection. Only the final execution boundary is observed instead of run.
    monkeypatch.setattr(panel, "prepare_context_sensitive_operation", lambda *_args: None)
    try:
        with explicit_parameter_edit(panel):
            panel.auto_recalculate_result_chk.setChecked(True)
            assert set_current_algo_mode(panel, "Edges")
        assert panel.auto_recalculate_result_chk.isChecked()
        assert panel.request_auto_recalculate_result("queued_before_plugin")
        assert panel.automatic_compute.timer.isActive()
        port = owner_service(panel, "cv.authoring", guard=lambda: None)
        preview = port.preview_pipeline(_pipeline())
        receipt = port.apply_pipeline(preview["token"])
        assert receipt["executed"] is False and receipt["activated"]
        assert receipt["processing_mode"] == UI_MODE_PIPELINE_LINEAR
        assert get_current_algo_ui_mode(panel) == UI_MODE_PIPELINE_LINEAR
        assert not panel.automatic_compute.timer.isActive()
        qtbot.wait(250)
        assert not submitted
        qtbot.mouseClick(panel.apply_btn, Qt.MouseButton.LeftButton)
        assert len(submitted) == 1
        assert submitted[0]["mode"] == UI_MODE_PIPELINE_LINEAR
        assert submitted[0]["pipeline"].steps[0].type == "canny"
    finally:
        panel.shutdown()


@pytest.mark.parametrize("change", ["draft", "project", "context", "guard", "busy", "discard"])
def test_pipeline_preview_is_guarded_and_single_use(ports, change):
    preview = ports.cv.preview_pipeline(_pipeline())
    if change == "draft":
        ports.panel.pipeline_editor.import_spec(PipelineSpec(
            cv_mode="gui_automation", steps=[StepSpec("different", "adaptive_threshold")]))
    elif change == "project":
        ports.canvas.data_manager.current_project_id = "project-two"
    elif change == "context":
        ports.panel.execution_context.method_catalog_submode = "default"
    elif change == "guard":
        ports.state.active = False
    elif change == "busy":
        ports.panel.context_ports.jobs = SimpleNamespace(is_running=True)
    else:
        ports.cv.discard(preview["token"])
    before = deepcopy(ports.panel.pipeline_editor.get_spec())
    with pytest.raises((ValueError, RuntimeError)):
        ports.cv.apply_pipeline(preview["token"])
    assert ports.panel.pipeline_editor.get_spec() == before


@pytest.mark.parametrize("payload", [
    {"steps": [{"id": "forbidden", "type": "hsv_mask"}]},
    {"steps": [{"id": "unknown", "type": "not_a_method"}]},
    {"steps": [{"id": "a", "type": "canny", "params": {"value": float("nan")}}]},
    {"steps": [{"id": "a", "type": "canny", "surprise": True}]},
])
def test_pipeline_rejects_forbidden_or_malformed_specs(ports, payload):
    before = ports.cv.pipeline()
    with pytest.raises(ValueError):
        ports.cv.preview_pipeline(payload)
    assert ports.cv.pipeline() == before
