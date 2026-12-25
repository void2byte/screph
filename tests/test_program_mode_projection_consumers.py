"""A broken desktop projection blocks new work without revoking saved subjects."""

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QLabel

from screen_selector.program_mode_runtime import program_mode_projection_error
from screen_selector.selector.application.mode_feature_profiles import feature_profile_for_owner
from screen_selector.selector.application.selector_mode import SelectorCapability, SelectorMode
from tests.test_cv_program_mode_image_projection import _panel


ERROR = "projection_rollback_failed:broken.refresh"


def _block(panel):
    panel.mw.program_mode_transition_service = SimpleNamespace(projection_error=ERROR)
    panel.metrics_label = QLabel(panel)


def test_projection_error_resolves_existing_owner_graph_without_subject_gate():
    owner = SimpleNamespace(program_mode_transition_service=SimpleNamespace(projection_error=ERROR))
    panel = SimpleNamespace(mw=owner)
    owner.panel = panel
    assert program_mode_projection_error(SimpleNamespace(_panel=panel)) == ERROR
    assert program_mode_projection_error(SimpleNamespace(_main_window=owner)) == ERROR
    # A frozen headless subject has its own authority, independent of desktop widgets.
    assert program_mode_projection_error(SimpleNamespace(plan=object(), inputs=object())) == ""


def test_real_partial_failure_blocks_cv_dispatch_and_recovery_restores_authoring(qtbot, monkeypatch):
    from tests.test_program_mode_projection import composed
    from screen_selector.cv.panel import apply_handler
    settings, owner, service, _calls = composed(monkeypatch)
    panel = _panel(qtbot)
    panel.mw = owner
    panel.metrics_label = QLabel(panel)
    owner.program_mode_transition_service = service
    monkeypatch.setattr(
        "screen_selector.selector.application.program_mode_workspace_refresh.refresh_cv_mode_workspaces",
        lambda _panel, *, context: ("broken.refresh",),
    )
    assert service.transition("uav").status == "partial_failed"
    assert settings.values["cv.app_mode"] == "general"
    monkeypatch.setattr(
        "screen_selector.cv.variant_lab.editor_scope.dispatch_scoped_apply",
        lambda _panel: pytest.fail("Broken projection reached CV dispatch"),
    )
    apply_handler.execute_apply(panel, show_warning_dialogs=False)
    assert ERROR in panel.metrics_label.text()
    profile = feature_profile_for_owner(owner)
    assert profile.allows(SelectorCapability.FEATURE_VIEW)
    assert profile.allows(SelectorCapability.CV_WORKSPACE)
    assert not profile.allows(SelectorCapability.FEATURE_AUTHOR)
    assert panel.isEnabled()
    monkeypatch.setattr(
        "screen_selector.selector.application.program_mode_workspace_refresh.refresh_cv_mode_workspaces",
        lambda _panel, *, context: (),
    )
    assert service.transition("general").ok
    reached = []
    monkeypatch.setattr(
        "screen_selector.cv.variant_lab.editor_scope.dispatch_scoped_apply",
        lambda _panel: reached.append(_panel) or True,
    )
    apply_handler.execute_apply(panel, show_warning_dialogs=False)
    assert reached == [panel]
    assert feature_profile_for_owner(owner).allows(SelectorCapability.FEATURE_AUTHOR)


def test_auto_tune_new_work_blocks_but_stop_remains_available(qtbot, monkeypatch):
    from screen_selector.cv.auto_tune import ui
    from screen_selector.cv.auto_tune.tasks import AutoTuneTasks
    panel = _panel(qtbot)
    _block(panel)
    monkeypatch.setattr(ui, "get_auto_tuner", lambda _panel: pytest.fail("Blocked tuning initialized a resource"))
    ui.on_auto_tune(panel, show_dialog=False)
    assert ERROR in panel.metrics_label.text()
    tasks = AutoTuneTasks(panel)
    with pytest.raises(ValueError, match="projection_rollback_failed"):
        tasks.prepare({})
    tasks.cancel("")
    assert not tasks.busy
    tasks.shutdown()


@pytest.mark.parametrize("domain", ["industrial", "uav"])
def test_new_domain_run_blocks_before_reading_inputs_and_preserves_result(qtbot, domain):
    from screen_selector.cv.panel.industrial_workspace import run_industrial_cv_plan
    from screen_selector.cv.panel.uav_workspace import run_uav_cv_plan
    panel = _panel(qtbot)
    _block(panel)
    result = object()
    setattr(panel, domain + "_cv_run", result)
    with pytest.raises(RuntimeError, match="projection_rollback_failed"):
        (run_industrial_cv_plan if domain == "industrial" else run_uav_cv_plan)(panel)
    assert getattr(panel, domain + "_cv_run") is result


def test_video_start_blocks_before_source_and_controller_dispatch(qtbot):
    from screen_selector.cv.panel.video_workspace import VideoCvWorkspace
    panel = _panel(qtbot)
    _block(panel)
    workspace = SimpleNamespace(_panel=panel, status_label=QLabel(panel))
    VideoCvWorkspace._start(workspace)
    assert ERROR in workspace.status_label.text()


def test_blocked_video_start_preserves_authored_range_and_retained_run(qtbot):
    from tests.test_cv_video_workspace import _Settings, _mode_projection_workspace
    workspace, _original, _alternate = _mode_projection_workspace(qtbot, _Settings())
    workspace._panel.active_temporal_run_id = "retained-run"
    workspace._panel.mw.program_mode_transition_service = SimpleNamespace(projection_error=ERROR)
    workspace._start()
    assert ERROR in workspace.status_label.text()
    assert workspace._panel.active_temporal_run_id == "retained-run"
    assert workspace.effective_params()["history"] == 237
    assert (workspace.start_spin.value(), workspace.end_spin.value()) == (3, 8)


def test_task_catalog_retains_values_and_blocks_new_draft(qtbot, monkeypatch):
    from screen_selector.cv.task_catalog.ui import CVTaskCatalogWidget
    from ui_common import notifications
    panel = _panel(qtbot)
    widget = CVTaskCatalogWidget(panel, panel)
    values = widget.parameters_widget.values()
    task, recipe = widget.task_box.currentData(), widget.recipe_box.currentData()
    _block(panel)
    observed = []
    monkeypatch.setattr(notifications, "information", lambda _parent, _title, message: observed.append(message))
    widget._create_draft()
    assert observed and ERROR in observed[0]
    assert (widget.task_box.currentData(), widget.recipe_box.currentData()) == (task, recipe)
    assert widget.parameters_widget.values() == values


def test_selector_block_preserves_view_and_prevents_new_element_gesture(qtbot):
    from screen_selector.selector.ui.canvas.elements.controller import ElementController
    panel = _panel(qtbot)
    _block(panel)
    owner = panel.mw
    owner.mode_transition_service = SimpleNamespace(current_mode=SelectorMode.GENERAL)
    owner.settings_manager = panel.mw.settings_manager
    statuses = []
    owner.update_status_bar = statuses.append
    controller = ElementController(None, None, None, {}, owner, None)
    # No input/view is supplied: the guard must precede gesture creation.
    controller.handle_mouse_press(None, None)
    assert not controller.is_creating_element and controller.region_draft is None
    assert statuses and ERROR in statuses[0]
    profile = feature_profile_for_owner(owner)
    assert profile.mode is SelectorMode.GENERAL
    assert profile.allows(SelectorCapability.FEATURE_VIEW)
    assert not profile.allows(SelectorCapability.FEATURE_APPLY)
    assert not profile.allows(SelectorCapability.FEATURE_EDIT)
