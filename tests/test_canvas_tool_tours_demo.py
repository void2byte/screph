"""Finite Canvas tool tour routes, authored speech, and the settings menu pathway."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QDockWidget, QMainWindow, QMenu, QToolButton, QWidget

from application_test_lab.journeys.base import PrerequisiteUnavailable
from application_test_lab.journeys.canvas_tool_tours_content import (
    INTRO, SCENES, TOUR_IDS, scenario_id as tour_scenario, tour_of,
)


@pytest.mark.parametrize("scenario_id", tuple(tour_scenario(tour) for tour in TOUR_IDS))
def test_tool_tour_is_runnable_route_with_narration(qapp, tmp_path, scenario_id):
    from application_test_lab.catalog import scenario_catalog
    from application_test_lab.demonstrations import DEMONSTRATIONS, demo_plan
    from application_test_lab.help_topics import get_topic
    from application_test_lab.narration import normalized_text, text_key
    from application_test_lab.narration_catalog import source_texts
    from application_test_lab.registry import create_execution
    from application_test_lab.journeys.canvas_tool_tours import CanvasToolTourExecution

    assert sum(d.scenario_id == scenario_id for d in DEMONSTRATIONS) == 1
    assert sum(d.scenario_id == scenario_id for d in scenario_catalog()) == 1
    parameters = demo_plan((scenario_id,), {}).parameters[scenario_id]
    assert parameters["narration_enabled"] and not parameters["show_hints"]
    assert parameters["record_video"]
    execution = create_execution(scenario_id, SimpleNamespace(workspace_root=tmp_path), parameters=parameters)
    assert isinstance(execution, CanvasToolTourExecution)
    assert execution.journey.__name__ == "canvas_tool_tours"
    execution.deleteLater()
    assert scenario_id in get_topic("canvas").scenario_ids
    inventory = source_texts()
    intro = INTRO[tour_of(scenario_id)][1]
    assert inventory[text_key(intro)] == normalized_text(intro)
    for _key, _title, visible, spoken in SCENES[tour_of(scenario_id)]:
        assert visible and spoken
        assert inventory[text_key(spoken)] == normalized_text(spoken)


def test_platform_set_tours_are_gone_from_every_catalog():
    from application_test_lab.catalog import scenario_catalog
    from application_test_lab.demo_character_cues import SCENE_CUES
    from application_test_lab.demo_visual_cues import SCENE_VISUAL_CUES
    from application_test_lab.demonstrations import DEMONSTRATIONS
    from application_test_lab.help_topics import get_topic

    assert TOUR_IDS == ("screph", "click_create")
    assert set(SCENES) == set(INTRO) == set(TOUR_IDS)
    known = {tour_scenario(tour) for tour in TOUR_IDS}
    removed = {"demo.canvas-interaction-profiles", "demo.canvas-profile-photoshop",
               "demo.canvas-profile-label_studio", "demo.canvas-profile-roboflow"}
    listed = ({d.scenario_id for d in DEMONSTRATIONS} | {d.scenario_id for d in scenario_catalog()}
              | set(get_topic("canvas").scenario_ids) | set(SCENE_CUES) | set(SCENE_VISUAL_CUES))
    assert not removed & listed
    assert {identity for identity in listed if "canvas-profile" in identity} == known


def test_click_create_option_uses_the_real_action_and_rejects_controller_mismatch(qtbot):
    from application_test_lab.journeys.canvas_tool_tours import ToolTourScene
    host = QWidget()
    qtbot.addWidget(host)
    gear = QToolButton(host)
    gear.setObjectName("canvasInteractionSettings")
    gear.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    menu = QMenu(host)
    menu.setObjectName("canvasInteractionSettingsMenu")
    gear.setMenu(menu)
    gear.show()
    host.show()
    canvas = SimpleNamespace(click_create=False)
    panel = SimpleNamespace(click_create=False)
    action = QAction("click", menu)
    action.setObjectName("canvasClickCreateEnabled")
    action.setCheckable(True)
    action.triggered.connect(lambda checked: (
        setattr(canvas, "click_create", checked), setattr(panel, "click_create", checked)))
    menu.addAction(action)
    scene = object.__new__(ToolTourScene)
    scene.gear, scene.menu, scene.canvas, scene.tools_panel = gear, menu, canvas, panel
    scene._set_click_create(True)
    assert panel.click_create is True and canvas.click_create is True
    scene.original_click_create = False
    scene._restore_click_create()
    assert panel.click_create is False and canvas.click_create is False
    action.triggered.disconnect()
    with pytest.raises(AssertionError, match="did not switch"):
        scene._set_click_create(True)


def test_tool_tour_restores_disabled_cursor_hints():
    from application_test_lab.journeys.canvas_tool_tours import ToolTourScene

    class HintView:
        cursor_hints_enabled = False

        def set_cursor_hints_enabled(self, enabled):
            self.cursor_hints_enabled = enabled

    view = HintView()
    scene = object.__new__(ToolTourScene)
    scene.scene = SimpleNamespace(view=view)
    scene.original_cursor_hints_enabled = view.cursor_hints_enabled
    view.set_cursor_hints_enabled(True)
    scene._restore_cursor_hints()
    assert view.cursor_hints_enabled is False


def test_tool_tour_fixture_chooses_ordinary_elements_and_restores_feature_intent(qtbot):
    from application_test_lab.journeys.canvas_tool_tours import ToolTourScene
    from screen_selector.selector.application.creation_tools import CreationIntent
    from screen_selector.selector.application.selector_mode import SelectorMode
    from screen_selector.selector.application.selector_mode_settings import SELECTOR_APP_MODE_KEY
    from screen_selector.selector.application.tool_preferences import ToolPreferences
    from screen_selector.selector.ui.tools.panel import ToolsPanel

    class Settings:
        def get_setting(self, key, default=None, expected_type=None):
            return SelectorMode.GENERAL.value if key == SELECTOR_APP_MODE_KEY else default

    panel = ToolsPanel(settings_manager=Settings())
    qtbot.addWidget(panel)
    panel.mode_changed.connect(panel.set_current_mode_display)
    panel.show()
    qtbot.waitExposed(panel)
    panel.set_current_mode_display("create_feature_region")
    original_spec = panel.current_creation_spec()
    original_preset = panel.current_tool_preset()
    original_preferences = panel.tool_preferences
    assert original_spec.intent is CreationIntent.FEATURE_REGION

    scene = object.__new__(ToolTourScene)
    scene.ex = SimpleNamespace()
    scene.tools_panel = panel
    scene.original_creation_spec = original_spec
    scene.original_tool_preset = original_preset
    scene.original_preferences = original_preferences
    scene.original_local_state_service = panel.local_state_service
    panel.tool_preferences = ToolPreferences.from_payload(original_preferences.to_payload())
    panel.local_state_service = None
    activations = []
    panel.creation_intent_combo.activated.connect(activations.append)

    scene._prepare_element_creation()
    assert activations == [panel.creation_intent_combo.findData(CreationIntent.ELEMENT.value)]
    assert panel.current_creation_spec().intent is CreationIntent.ELEMENT
    assert panel.current_tool_preset().mode == "create"
    assert panel.tool_preferences is not original_preferences
    scene._restore_creation_tool()
    scene._restore_tool_preferences()
    assert panel.current_creation_spec() == original_spec
    assert panel.current_tool_preset() == original_preset
    assert panel.tool_preferences is original_preferences
    assert panel.local_state_service is scene.original_local_state_service


@pytest.mark.parametrize("capture_visible, info_visible", ((True, True), (False, True), (False, False)))
def test_tool_tour_fixture_restores_original_dock_visibility(qtbot, capture_visible, info_visible):
    from application_test_lab.journeys.canvas_tool_tours import ToolTourScene

    host = QMainWindow()
    qtbot.addWidget(host)
    host.setCentralWidget(QWidget())
    host.capture_dock = QDockWidget("Capture", host)
    host.info_dock = QDockWidget("Info", host)
    host.capture_dock.setObjectName("profileTestCaptureDock")
    host.info_dock.setObjectName("profileTestInfoDock")
    host.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, host.capture_dock)
    host.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, host.info_dock)
    host.show()
    host.capture_dock.setVisible(capture_visible)
    host.info_dock.setVisible(info_visible)
    scene = object.__new__(ToolTourScene)
    scene.ex = SimpleNamespace(selector=host)
    scene.original_dock_state = host.saveState()
    scene.original_dock_visibility = (capture_visible, info_visible)
    host.capture_dock.hide()
    host.info_dock.hide()

    scene._restore_docks()
    assert (host.capture_dock.isVisible(), host.info_dock.isVisible()) == (capture_visible, info_visible)


def test_click_create_switch_holds_target_then_reopens_checked_option(qtbot, monkeypatch):
    from application_test_lab.journeys import canvas_tool_tours as route
    from ui_common.demo_timing import DemoTiming

    host = QWidget()
    qtbot.addWidget(host)
    host.show()
    gear = QToolButton(host)
    gear.show()
    menu = QMenu(host)
    action = menu.addAction("Создание кликом")
    action.setObjectName("canvasClickCreateEnabled")
    action.setCheckable(True)
    panel = SimpleNamespace(click_create=False)
    canvas = SimpleNamespace(click_create=False, mode=SimpleNamespace(value="universal"))
    action.triggered.connect(lambda checked: (setattr(panel, "click_create", checked),
                                              setattr(canvas, "click_create", checked)))
    timing = DemoTiming()
    observations = []
    events = []

    def point(_widget):
        yield ("point", None)

    def settle(seconds):
        return ("settle", seconds)

    def wait(predicate, _label):
        return ("wait", predicate)

    def open_menu():
        menu.show()
        yield ("open", None)

    def point_action(_widget, _action):
        yield ("point_action", None)

    def click(widget, _button, *, pos=None):
        assert widget is menu and pos is not None
        action.trigger()
        menu.close()

    monkeypatch.setattr(route, "QTest", SimpleNamespace(mouseClick=click))
    monkeypatch.setattr(route, "emit_timing", lambda _ex, event, **_data: events.append(event))
    scene = object.__new__(route.ToolTourScene)
    scene.menu, scene.gear, scene.tools_panel, scene.canvas = menu, gear, panel, canvas
    scene._open_settings_menu = open_menu
    scene._point_menu_action = point_action
    scene.ex = SimpleNamespace(
        done=False, cancel_requested=False,
        presentation=SimpleNamespace(timing=timing, point=point),
        cursor=SimpleNamespace(click_pulse=lambda: None),
        parameters={"screenshots": False},
        settle=settle, wait=wait,
        check=lambda *args, **kwargs: observations.append(("check", args, kwargs)),
    )
    for step in scene.switch_click_create(True):
        if step[0] == "wait":
            qtbot.waitUntil(step[1], timeout=1000)
        elif step[0] == "settle":
            observations.append(("settle", step[1], menu.isVisible(), action.isChecked()))

    holds = [item for item in observations if item[0] == "settle"]
    assert holds == [
        ("settle", timing.feedback, True, False),
        ("settle", timing.before_click, True, False),
        ("settle", timing.feedback, True, True),
    ]
    assert events.index("settings_menu_target") < events.index("select") < events.index("settings_menu_confirmed")
    assert panel.click_create is True and canvas.click_create is True
    assert not menu.isVisible()


def test_settings_menu_pointer_uses_shared_adaptive_duration(qapp):
    from application_test_lab.journeys.canvas_tool_tours import ToolTourScene
    from ui_common.demo_timing import DemoTiming

    calls = []
    timing = DemoTiming.for_pace(speed_percent=50)
    scene = object.__new__(ToolTourScene)
    scene.ex = SimpleNamespace(
        presentation=SimpleNamespace(timing=timing),
        parameters={"reduced_motion": False},
        cursor=SimpleNamespace(point=lambda _target, duration, **kwargs: (
            calls.append((duration, kwargs)), duration)[1]),
        settle=lambda seconds: seconds,
    )
    assert list(scene._point_menu_action(QWidget(), QAction("Screph"))) == [timing.pointer_move]
    assert calls == [(round(timing.pointer_move * 1000),
                      {"reduced_motion": False, "adaptive": True})]


def test_tool_tour_drag_waits_for_focus_before_the_first_event():
    from PySide6.QtCore import QEvent
    from application_test_lab.journeys.canvas_tool_tours import ToolTourScene

    state = {"active": False, "focus": False}
    events = []
    route = object.__new__(ToolTourScene)
    view = SimpleNamespace(setFocus=lambda _: events.append("focus-request"),
                           hasFocus=lambda: state["focus"])
    route.scene = SimpleNamespace(view=view, key=lambda _: events.append("escape"))
    route.ex = SimpleNamespace(
        selector=SimpleNamespace(raise_=lambda: None, activateWindow=lambda: None,
                                 isActiveWindow=lambda: state["active"]),
        presentation=SimpleNamespace(timing=SimpleNamespace(before_click=.45, drag=1, feedback=1)),
        wait=lambda predicate, *_: predicate, settle=lambda seconds: seconds,
        cursor=SimpleNamespace(trace=lambda *_a, **_k: events.append("trace"),
                               tracing=True, stop=lambda: None),
        parameters={"reduced_motion": False},
    )
    def point(*_):
        yield "point"
    route.point = point
    def mouse(event_type, *_args, **_kwargs):
        assert state["active"] and state["focus"]
        events.append(event_type)
    route._mouse = mouse
    flow = route.drag((80, 140, 65, 140))
    assert next(flow) == "point"
    assert next(flow) == .45
    ready = next(flow)
    assert not ready() and QEvent.Type.MouseButtonPress not in events
    state.update(active=True, focus=True)
    assert ready()
    next(flow)
    assert "trace" in events
    flow.close()
    assert QEvent.Type.MouseButtonRelease in events


def _processing_panel(qtbot, *, processing):
    from copy import deepcopy
    from PySide6.QtWidgets import QCheckBox, QComboBox
    from screen_selector.cv.panel.constants import MODE_KEY_ROLE, UI_MODE_NO_PROCESSING, UI_MODE_SINGLE_METHOD

    mode = QComboBox()
    methods = QComboBox()
    recalculate = QCheckBox()
    apply_future = QCheckBox()
    for widget in (mode, methods, recalculate, apply_future):
        qtbot.addWidget(widget)
    for key in (UI_MODE_NO_PROCESSING, UI_MODE_SINGLE_METHOD):
        mode.addItem(key)
        mode.setItemData(mode.count() - 1, key, MODE_KEY_ROLE)
    methods.addItem("Edges")
    methods.setItemData(0, "Edges", MODE_KEY_ROLE)
    mode.setCurrentIndex(int(processing))
    recalculate.setChecked(True)
    panel = SimpleNamespace(
        mode_box=mode, single_method_box=methods,
        auto_recalculate_result_chk=recalculate, auto_apply_future_chk=apply_future,
        _params_dirty=True, last_roi=None, _restoring_selection_analysis_state=False,
        automatic_compute=SimpleNamespace(invalidate=lambda: None),
    )
    params = {"threshold": 91} if processing else {}

    def apply_params(value):
        params.clear()
        params.update(deepcopy(value))
        if not panel._restoring_selection_analysis_state:
            panel._params_dirty = True

    panel.method_params_editor = SimpleNamespace(
        get_params=lambda: deepcopy(params), apply_external_params=apply_params,
    )
    return panel


@pytest.mark.parametrize("processing", [False, True])
@pytest.mark.parametrize("outcome", ["complete", "cancel", "failure"])
def test_tool_tour_isolates_cv_draft_before_canvas_and_restores_it(
    qtbot, tmp_path, monkeypatch, processing, outcome,
):
    from application_test_lab.journeys.canvas_tool_tours import CanvasToolTourExecution, canvas_tool_tours
    from application_test_lab.journeys.custom_method_demo import CustomMethodDemoExecution
    from screen_selector.cv.panel.constants import get_current_algo_ui_mode, UI_MODE_NO_PROCESSING
    from screen_selector.cv.panel.params import apply_or_save_if_dirty, has_dirty_params

    # Edited parameters without a current region: the tour may borrow the panel.
    panel = _processing_panel(qtbot, processing=processing)
    assert panel._params_dirty and not has_dirty_params(panel)
    original_mode = get_current_algo_ui_mode(panel)
    original_params = panel.method_params_editor.get_params()
    execution = CanvasToolTourExecution(
        SimpleNamespace(workspace_root=tmp_path), scenario_id=tour_scenario("screph"),
        parameters={"record_video": False, "screenshots": False}, journey=canvas_tool_tours,
    )
    calls = []

    def start(ex):
        ex.output.mkdir(parents=True)
        ex.panel = panel
        ex.selector = object()
        calls.append("start")
        assert ex.scene is None
        assert panel._params_dirty

    ready = [False]
    monkeypatch.setattr("application_test_lab.journeys.canvas_tool_tours.selector_ready",
                        lambda _: ready[0])
    monkeypatch.setattr(CustomMethodDemoExecution, "_advance", lambda _: None)
    monkeypatch.setattr(CustomMethodDemoExecution, "start", start)
    execution.start()
    execution._advance()
    assert panel._params_dirty  # Wait for startup before capturing its state.
    assert not hasattr(execution, "_tour_cv_fixture")
    ready[0] = True
    execution._advance()
    assert calls == ["start"]
    assert execution.scene is None
    assert get_current_algo_ui_mode(panel) == UI_MODE_NO_PROCESSING
    # The frame drawn by the tour becomes the current region.
    panel.last_roi = object()
    assert not has_dirty_params(panel)
    assert not panel.auto_recalculate_result_chk.isChecked()
    assert not panel.auto_apply_future_chk.isChecked()
    # Exercise the real guard called by MainWindow on the rectangle-tool click.
    monkeypatch.setattr("screen_selector.cv.panel.params.QMessageBox.exec",
                        lambda _: pytest.fail("Frame-only tour opened the dirty CV dialog"))
    apply_or_save_if_dirty(panel, None)

    def close_canvas():
        calls.append("canvas-close")
        panel.method_params_editor.apply_external_params({"temporary_canvas": True})
        panel.last_roi = None

    execution.scene = SimpleNamespace(close=close_canvas)
    failures = []
    completed = []
    execution.failed.connect(lambda error, _: failures.append(error))
    execution.completed.connect(completed.append)
    if outcome == "cancel":
        execution.cancel()
    else:
        execution._finish("gesture failed" if outcome == "failure" else "")

    assert calls == ["start", "canvas-close"]
    assert get_current_algo_ui_mode(panel) == original_mode
    assert panel.method_params_editor.get_params() == original_params
    assert panel._params_dirty
    assert panel.auto_recalculate_result_chk.isChecked()
    assert not panel.auto_apply_future_chk.isChecked()
    assert not panel._restoring_selection_analysis_state
    assert all(check["passed"] for check in execution.final_evidence["restoration"])
    if outcome == "complete":
        assert completed and not failures
    else:
        assert failures == ["Live journey cancelled" if outcome == "cancel" else "gesture failed"]
    execution.deleteLater()


def test_tool_tour_is_refused_while_the_current_region_has_unsaved_parameters(qtbot, tmp_path, monkeypatch):
    from application_test_lab.journeys.canvas_tool_tours import CanvasToolTourExecution, canvas_tool_tours
    from application_test_lab.journeys.custom_method_demo import CustomMethodDemoExecution
    from screen_selector.cv.panel.constants import get_current_algo_ui_mode, UI_MODE_SINGLE_METHOD
    from screen_selector.cv.panel.params import has_dirty_params

    panel = _processing_panel(qtbot, processing=True)
    panel.last_roi = object()

    def execution():
        return CanvasToolTourExecution(
            SimpleNamespace(workspace_root=tmp_path,
                            ensure_selector=lambda: SimpleNamespace(canvas_controller=object(), cv_panel_widget=panel)),
            scenario_id=tour_scenario("screph"),
            parameters={"record_video": False, "screenshots": False}, journey=canvas_tool_tours,
        )

    def draft_is_untouched():
        return (get_current_algo_ui_mode(panel) == UI_MODE_SINGLE_METHOD and has_dirty_params(panel)
                and panel.method_params_editor.get_params() == {"threshold": 91}
                and panel.auto_recalculate_result_chk.isChecked())

    # The Selector stub has no window methods: the refusal precedes any change of the window.
    with pytest.raises(PrerequisiteUnavailable, match="сохраните или отмените"):
        execution().start()
    assert draft_is_untouched()

    def start(ex):
        ex.output.mkdir(parents=True)
        ex.panel, ex.selector = panel, object()

    # The draft may also appear while the Selector is still starting.
    monkeypatch.setattr(CustomMethodDemoExecution, "start", start)
    monkeypatch.setattr("application_test_lab.journeys.canvas_tool_tours.selector_ready", lambda _: True)
    late = execution()
    blocked, failed = [], []
    late.blocked.connect(lambda error, _: blocked.append(error))
    late.failed.connect(lambda error, _: failed.append(error))
    late.start()
    late._advance()
    assert late.done and not failed
    assert len(blocked) == 1 and "сохраните или отмените" in blocked[0]
    assert draft_is_untouched()
    late.deleteLater()


def test_tool_tour_cv_setup_failure_restores_draft_and_reports_failure(qtbot, tmp_path, monkeypatch):
    from application_test_lab.journeys.canvas_tool_tours import CanvasToolTourExecution, canvas_tool_tours
    from application_test_lab.journeys.custom_method_demo import CustomMethodDemoExecution
    from screen_selector.cv.panel.constants import get_current_algo_ui_mode, UI_MODE_SINGLE_METHOD

    panel = _processing_panel(qtbot, processing=True)
    panel.mode_box.removeItem(0)  # No no-processing mode: fail closed.
    execution = CanvasToolTourExecution(
        SimpleNamespace(workspace_root=tmp_path), scenario_id=tour_scenario("screph"),
        parameters={"record_video": False, "screenshots": False}, journey=canvas_tool_tours,
    )

    def start(ex):
        ex.output.mkdir(parents=True)
        ex.panel = panel
        ex.selector = object()

    monkeypatch.setattr(CustomMethodDemoExecution, "start", start)
    monkeypatch.setattr("application_test_lab.journeys.canvas_tool_tours.selector_ready", lambda _: True)
    monkeypatch.setattr(CustomMethodDemoExecution, "_advance", lambda _: pytest.fail("Setup failed before scene"))
    failures = []
    execution.failed.connect(lambda error, _: failures.append(error))
    execution.start()
    execution._advance()
    assert execution.done
    assert failures == ["CV no-processing mode is unavailable"]
    assert get_current_algo_ui_mode(panel) == UI_MODE_SINGLE_METHOD
    assert panel.method_params_editor.get_params() == {"threshold": 91}
    assert panel._params_dirty
    assert panel.auto_recalculate_result_chk.isChecked()
    assert all(check["passed"] for check in execution.final_evidence["restoration"])
    execution.deleteLater()
