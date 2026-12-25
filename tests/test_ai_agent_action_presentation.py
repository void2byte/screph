"""Real CV owner changes are presented without replaying or retaining stale values."""
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QRect
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QSpinBox, QTabWidget, QVBoxLayout, QWidget

from ai_agent import AIAgentRuntime
from ai_agent.contracts import ActionRequest, ActionResult, ActionStatus, AgentContextSnapshot
from ai_agent.ui.action_presentation import AgentActionPresentationController
from screen_selector.cv.methods.core.params_editor import MethodParamsEditor
from screen_selector.cv.panel.constants import MODE_KEY_ROLE
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.pipeline.method_graph_ui.models import GraphNodeSpec, GraphSpec
from screen_selector.cv.pipeline.method_graph_ui.method_graph_view import CVMethodGraphViewWidget
from tests.test_ai_agent_cv_param_patch_routes import _SettingsManager
from tests.test_method_params_editor import _PanelStub


def _surface(qtbot, *, mode="full"):
    # These receipts check the pacing contract, which belongs to the full mode.
    panel = _PanelStub()
    panel.settings_manager = _SettingsManager({"ai_agent.enabled": True, "ai_agent.action_display_mode": mode})
    qtbot.addWidget(panel)
    layout = QVBoxLayout(panel)
    panel.mode_box = QComboBox(panel)
    panel.mode_box.addItem("Операция")
    panel.mode_box.setItemData(0, "single_method", MODE_KEY_ROLE)
    panel.mode_box.addItem("Схема")
    panel.mode_box.setItemData(1, "pipeline_graph", MODE_KEY_ROLE)
    panel.single_method_box = QComboBox(panel)
    panel.single_method_box.addItem("Границы")
    panel.single_method_box.setItemData(0, "Edges", MODE_KEY_ROLE)
    panel.apply_to_full_image_chk = QCheckBox(panel)
    for widget in (panel.mode_box, panel.single_method_box, panel.apply_to_full_image_chk):
        layout.addWidget(widget)
    panel.method_params_editor = MethodParamsEditor(panel, include_auto_tune=False)
    layout.addWidget(panel.method_params_editor)
    panel.method_params_editor.set_mode("Edges")
    panel.method_params_editor.update_params({"threshold1": 10, "threshold2": 120})
    # A real StepSpec deliberately has no title attribute.
    spec = PipelineSpec(steps=[StepSpec("edge", "canny", params={"threshold1": 10})])
    panel.pipeline_editor = SimpleNamespace(get_spec=lambda: spec)
    panel.resize(560, 720)
    panel.show()
    qtbot.waitExposed(panel)
    runtime = AIAgentRuntime(settings_manager=panel.settings_manager)
    runtime.attach("cv", panel)
    workspace = QWidget()
    qtbot.addWidget(workspace)
    workspace.runtime = runtime
    workspace.context = AgentContextSnapshot(source="cv", project_path="project-A")
    workspace.store = SimpleNamespace(session_id="session-A")
    workspace.views = SimpleNamespace(status_label=QLabel("Agent", workspace))
    controller = AgentActionPresentationController(workspace)
    controller.presenter.reduced_motion = True
    return panel, workspace, runtime, controller


def _apply(runtime, controller, value=40):
    request = ActionRequest("cv.apply_param_patch", {"patch": {"threshold1": value}})
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW
    request = replace(request, confirmed=True, preview_token=preview.preview_token)
    calls = []
    def operation():
        calls.append(request)
        return runtime.apply_action(request)
    result = controller.execute(request, operation)
    assert len(calls) == 1
    assert result.status is ActionStatus.APPLIED, result
    return request, result


def test_applied_cv_parameter_and_real_undo_share_receipt_bound_presentation(qtbot):
    panel, _workspace, runtime, controller = _surface(qtbot)
    seen = []
    controller.presenter.step_presented.connect(lambda _index, step: seen.append(step))
    request, result = _apply(runtime, controller)
    qtbot.waitUntil(lambda: bool(seen))
    assert panel.method_params_editor.get_params()["threshold1"] == 40
    assert len(seen) == 1
    assert seen[-1].resolve() is panel.method_params_editor.parameter_widget("threshold1")
    assert "10 → 40" in controller.presenter.caption.text()
    # A consumed preview remains blocked; visualization cannot bypass authority.
    assert runtime.apply_action(request).status is ActionStatus.BLOCKED
    reverted = controller.execute(request, lambda: runtime.revert_action(result.output_payload["revert_token"]))
    qtbot.waitUntil(lambda: controller.presenter.caption is not None)
    assert reverted.status is ActionStatus.APPLIED
    assert panel.method_params_editor.get_params()["threshold1"] == 10
    assert "40 → 10" in controller.presenter.caption.text()
    controller.cancel()
    assert not controller.presenter.active


def test_next_applied_cv_value_waits_for_previous_receipt_to_be_shown(qtbot):
    panel, _workspace, runtime, controller = _surface(qtbot)
    seen = []
    controller.presenter.step_presented.connect(lambda _index, step: seen.append(step.text))
    _apply(runtime, controller, 40)
    # The layout callback has not run, but the continuation must already wait.
    assert controller.active and not controller.presenter.active

    def next_change():
        assert len(seen) == 1 and "10 → 40" in seen[0]
        assert panel.method_params_editor.get_params()["threshold1"] == 40
        _apply(runtime, controller, 70)

    assert controller.defer_until_idle(next_change)
    qtbot.waitUntil(lambda: len(seen) == 2, timeout=10000)
    assert "40 → 70" in seen[1]
    assert panel.method_params_editor.get_params()["threshold1"] == 70
    controller.cancel()


def test_language_change_drops_old_caption_without_stranding_task_continuation(qtbot):
    panel, workspace, runtime, controller = _surface(qtbot)
    seen, continued = [], []
    controller.presenter.step_presented.connect(lambda *_: seen.append(True))
    _apply(runtime, controller)
    assert controller.defer_until_idle(lambda: continued.append(True))
    QCoreApplication.sendEvent(workspace, QEvent(QEvent.Type.LanguageChange))
    qtbot.waitUntil(lambda: bool(continued))
    assert continued == [True] and not seen and not controller.active
    assert panel.method_params_editor.get_params()["threshold1"] == 40


@pytest.mark.parametrize("change", ["parameter", "session", "project", "cancel"])
def test_old_value_is_removed_during_hold_after_manual_or_context_change(qtbot, change):
    panel, workspace, runtime, controller = _surface(qtbot)
    _apply(runtime, controller)
    qtbot.waitUntil(lambda: controller.presenter.active)
    assert controller.presenter.active
    if change == "parameter":
        panel.method_params_editor.parameter_widget("threshold1").setValue(63)
    elif change == "session":
        workspace.store.session_id = "session-B"
    elif change == "project":
        workspace.context = replace(workspace.context, project_path="project-B")
    else:
        controller.cancel()
    qtbot.waitUntil(lambda: not controller.presenter.active)
    assert controller.presenter.caption is None


def test_blocked_action_and_presentation_failure_do_not_replay_mutation(qtbot, monkeypatch, caplog):
    panel, _workspace, runtime, controller = _surface(qtbot)
    request = ActionRequest("cv.apply_param_patch", {"patch": {"threshold1": 40}})
    result = controller.execute(request, lambda: runtime.apply_action(request))
    assert result.status is ActionStatus.BLOCKED
    assert not controller.presenter.active
    assert panel.method_params_editor.get_params()["threshold1"] == 10
    def failed_display(_steps):
        raise RuntimeError("unavailable view")
    monkeypatch.setattr(controller.presenter, "present", failed_display)
    _request, result = _apply(runtime, controller)
    continued = []
    assert controller.defer_until_idle(lambda: continued.append(True))
    qtbot.waitUntil(lambda: bool(continued))
    assert continued == [True] and not controller.active
    qtbot.waitUntil(lambda: "agent.presentation.display_failed" in caplog.text)
    assert result.status is ActionStatus.APPLIED
    assert panel.method_params_editor.get_params()["threshold1"] == 40
    assert not controller.presenter.active


def test_save_cue_follows_its_receipt_destination_but_not_another_project(qtbot):
    panel, workspace, _runtime, controller = _surface(qtbot)
    panel.mw = SimpleNamespace(tools_panel=SimpleNamespace(save_btn=panel.single_method_box))
    result = ActionResult(kind="project.save_current", competence="project_data",
                          status=ActionStatus.APPLIED, message="Saved",
                          output_payload={"saved_project_path": "project-B"})
    controller.execute(ActionRequest("project.save_current"), lambda: result)
    # Task receipt processing runs before the zero-delay presentation callback.
    workspace.context = replace(workspace.context, project_path="project-B")
    qtbot.waitUntil(lambda: controller.presenter.active)
    assert "Saved" in controller.presenter.caption.text()
    workspace.context = replace(workspace.context, project_path="project-C")
    qtbot.waitUntil(lambda: not controller.presenter.active)


def test_graph_node_revealed_and_clipped_without_selection_or_spec_changes(qtbot):
    panel, _workspace, _runtime, controller = _surface(qtbot)
    panel.method_params_editor.hide()
    graph = CVMethodGraphViewWidget(panel)
    panel.layout().addWidget(graph)
    panel.mode_box.setCurrentIndex(1)
    spec = GraphSpec(nodes=[GraphNodeSpec("edge", "canny", "Границы", params={"threshold1": 10}, position=(2200, 100))])
    graph.set_graph_spec(deepcopy(spec))
    generation = [0]
    panel.pipeline_editor = SimpleNamespace(
        graph_host=SimpleNamespace(graph_view=graph),
        get_graph_spec=lambda: spec,
        get_spec=lambda: PipelineSpec(),
        get_graph_authority_generation=lambda: generation[0],
    )
    qtbot.waitUntil(lambda: graph.isVisible())
    graph.view.horizontalScrollBar().setValue(0)
    selected = graph.get_selected_node_id()
    def operation():
        spec.nodes[0].params["threshold1"] = 70
        generation[0] += 1
        graph.set_graph_spec(deepcopy(spec))
        return ActionResult(ActionStatus.APPLIED, "cv.patch_graph", "cv")
    result = controller.execute(ActionRequest("cv.patch_graph"), operation)
    assert result.status is ActionStatus.APPLIED
    qtbot.waitUntil(lambda: controller.presenter.active)
    assert controller.presenter.active
    assert "10 → 70" in controller.presenter.caption.text()
    assert graph.get_selected_node_id() == selected
    assert generation == [1] and spec.nodes[0].position == (2200, 100)
    cursor_rect = controller.presenter.cursor.target_rect
    viewport = graph.view.viewport()
    viewport_rect = QRect(viewport.mapTo(panel, QPoint()), viewport.size())
    assert viewport_rect.contains(cursor_rect)
    assert not cursor_rect.isEmpty()
    generation[0] += 1
    qtbot.waitUntil(lambda: not controller.presenter.active)


def test_capture_frequency_resolves_actual_control_and_normalized_value(qtbot):
    _panel, workspace, _runtime, controller = _surface(qtbot)
    capture = QWidget()
    qtbot.addWidget(capture)
    spin = QSpinBox(capture)
    spin.setRange(1, 60)
    spin.setValue(4)
    QVBoxLayout(capture).addWidget(spin)
    capture.get_fps = spin.value
    capture.controller = SimpleNamespace(view=SimpleNamespace(ui_manager=SimpleNamespace(fps_spinbox=spin)))
    workspace.runtime.action_router.adapters["capture"] = SimpleNamespace(capture_widget=capture)
    capture.show()
    qtbot.waitExposed(capture)
    def operation():
        spin.setValue(100)  # Capture control enforces its own range.
        return ActionResult(ActionStatus.APPLIED, "capture.set_fps", "capture")
    controller.execute(ActionRequest("capture.set_fps", {"fps": 100}), operation)
    qtbot.waitUntil(lambda: controller.presenter.active)
    assert spin.value() == 60
    assert "4 → 60 FPS" in controller.presenter.caption.text()
    spin.setValue(30)
    qtbot.waitUntil(lambda: not controller.presenter.active)


def test_collapsed_processing_block_is_temporarily_revealed_and_stop_restores_it(qtbot):
    from screen_selector.cv.panel.panel_block import PanelBlock

    panel, _workspace, runtime, controller = _surface(qtbot)
    editor = panel.method_params_editor
    panel.layout().removeWidget(editor)
    block = PanelBlock("Parameters", parent=panel)
    block.setContent(editor)
    panel.layout().addWidget(block)
    block.set_display_mode("collapsed")
    _apply(runtime, controller)
    qtbot.waitUntil(lambda: controller.presenter.active)
    assert block.display_mode() == "open"
    assert editor.parameter_widget("threshold1").isVisible()
    controller.cancel()
    assert block.display_mode() == "collapsed"
    assert editor.get_params()["threshold1"] == 40


def test_stop_before_deferred_presentation_does_not_restore_a_cancelled_cue(qtbot):
    panel, _workspace, runtime, controller = _surface(qtbot)
    seen = []
    controller.presenter.step_presented.connect(lambda *_: seen.append(True))
    _apply(runtime, controller)
    continued = []
    assert controller.defer_until_idle(lambda: continued.append(True))
    controller.cancel()
    # Drain the already queued post-layout callback, not a product-side delay.
    qtbot.wait(40)
    assert not seen and not continued and not controller.active
    assert panel.method_params_editor.get_params()["threshold1"] == 40


def test_only_selector_surface_tab_is_revealed_and_restored(qtbot):
    panel, _workspace, runtime, controller = _surface(qtbot)
    tabs = QTabWidget()
    qtbot.addWidget(tabs)
    other = QWidget(tabs)
    tabs.addTab(other, "Capture")
    tabs.addTab(panel, "Processing")
    panel.mw.capture_tabs = tabs
    tabs.resize(680, 840)
    tabs.show()
    qtbot.waitExposed(tabs)
    assert tabs.currentWidget() is other and not panel.isVisible()
    _apply(runtime, controller)
    qtbot.waitUntil(lambda: controller.presenter.active)
    assert tabs.currentWidget() is panel
    assert panel.mode_box.currentData(MODE_KEY_ROLE) == "single_method"
    controller.cancel()
    assert tabs.currentWidget() is other
    assert panel.method_params_editor.get_params()["threshold1"] == 40


@pytest.mark.parametrize("surface", ["tab", "block"])
def test_stop_reentered_during_reveal_restores_view_and_does_not_resume_it(qtbot, surface):
    from screen_selector.cv.panel.panel_block import PanelBlock

    panel, _workspace, runtime, controller = _surface(qtbot)
    seen = []
    controller.presenter.step_presented.connect(lambda *_: seen.append(True))
    if surface == "tab":
        tabs = QTabWidget()
        qtbot.addWidget(tabs)
        tabs.addTab(QWidget(tabs), "Capture")
        tabs.addTab(panel, "Processing")
        panel.mw.capture_tabs = tabs
        tabs.resize(680, 840)
        tabs.show()
        qtbot.waitExposed(tabs)
        tabs.currentChanged.connect(lambda index: controller.cancel() if index == 1 else None)
        restored = lambda: tabs.currentIndex() == 0
    else:
        editor = panel.method_params_editor
        panel.layout().removeWidget(editor)
        block = PanelBlock("Parameters", parent=panel)
        block.setContent(editor)
        panel.layout().addWidget(block)
        block.set_display_mode("collapsed")
        block.displayModeChanged.connect(lambda mode: controller.cancel() if mode == "open" else None)
        restored = lambda: block.display_mode() == "collapsed"
    _apply(runtime, controller)
    qtbot.wait(70)
    assert restored() and not controller._restores
    assert not seen and not controller.presenter.active
    assert panel.method_params_editor.get_params()["threshold1"] == 40
