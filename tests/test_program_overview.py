from types import SimpleNamespace

import pytest


def _finish(generator):
    while True:
        try:
            next(generator)
        except StopIteration as result:
            return result.value


def test_program_overview_is_first_catalog_entry_and_default_plan_is_presentation_ready():
    from application_test_lab.catalog import scenario_catalog
    from application_test_lab.demonstrations import demo_plan

    catalog = scenario_catalog()
    assert catalog[0].scenario_id == "demo.program-overview"

    plan = demo_plan(["demo.program-overview"], {})
    parameters = plan.parameters["demo.program-overview"]
    assert plan.scenario_ids == ("demo.program-overview",)
    assert parameters["narration_enabled"] is True
    assert parameters["show_hints"] is False


def test_overview_narration_inventory_contains_intro_and_every_scene():
    from application_test_lab.demonstration_speech import russian_speech_text
    from application_test_lab.demonstrations import DEMONSTRATIONS
    from application_test_lab.narration import normalized_text
    from application_test_lab.narration_catalog import source_texts
    from application_test_lab.program_overview.content import SCENES

    inventory = set(source_texts().values())
    definition = next(item for item in DEMONSTRATIONS if item.scenario_id == "demo.program-overview")
    assert normalized_text(definition.description) in inventory
    from application_test_lab.lighting_demo.content import SCENES as LIGHTING_SCENES
    assert len(SCENES) == 16 + len(LIGHTING_SCENES)
    assert all(russian_speech_text(item.speech_text) in inventory for item in SCENES)


@pytest.mark.parametrize("broken", [False, True])
def test_program_overview_orders_navigation_presentation_and_voice_wait(monkeypatch, tmp_path, qtbot, broken):
    import application_test_lab.program_overview.execution as module
    from application_test_lab import narration as narration_module

    from PySide6.QtWidgets import QWidget, QVBoxLayout, QComboBox, QTabWidget, QPushButton, QCheckBox
    from application_test_lab.program_overview.focus import resolve_target
    events = []
    selector = QWidget()
    qtbot.addWidget(selector)
    layout = QVBoxLayout(selector)
    intent = QComboBox(selector)
    intent.setObjectName("ToolsPanelCreationIntentCombo")
    layout.addWidget(intent)
    tabs = QTabWidget(selector)
    tabs.addTab(QWidget(), "Elements")
    tabs.addTab(QWidget(), "Graph")
    tabs.tabBar().setObjectName("structure_tabs")
    layout.addWidget(tabs)
    selector.info_panel_widget = SimpleNamespace(element_tree_tabs=tabs)
    controls = {}
    for name, cls in (("apply_to_full_image_chk", QCheckBox), ("apply_now_btn", QPushButton),
                      ("voice_annotate_btn", QPushButton), ("agent_voice_task_btn", QPushButton)):
        control = cls(name, selector)
        control.setObjectName(name)
        controls[name] = control
        layout.addWidget(control)
    selector.cv_panel_widget = SimpleNamespace(**controls)
    selector.tools_panel = SimpleNamespace(**controls)
    selector.show()

    class FakeRecording:
        current = None
        def __init__(self, *_args, **_kwargs):
            pass

        def start_step(self, step, text, record=True):
            events.append(("record-start", step["id"]))

        def end_step(self):
            events.append(("record-end",))

        def close(self):
            events.append(("record-close",))

    class FakePresentation:
        def __init__(self, *_args):
            self.cursor = SimpleNamespace(stop=lambda: None)
            self.overlay = SimpleNamespace(badge=SimpleNamespace(setText=lambda _text: None))

        def present(self, title, narration):
            events.append(("present", title))

    class FakeNavigation:
        def __init__(self, *_args):
            pass

        def show(self, surface):
            events.append(("visible", surface))
            if broken and surface == module.SCENES[1].surface:
                raise RuntimeError("Missing scene control")
            yield None

        def _point(self, widget):
            assert widget.isVisible() and widget.isEnabled()
            events.append(("point", widget.objectName()))
            yield None
            return widget

    def fake_introduction(ex, *_args, **_kwargs):
        events.append(("introduction",))
        yield None

    def fake_start_speaking(_ex, text):
        events.append(("voice-start", text))

    def fake_finish_speaking(_ex, **_kwargs):
        events.append(("voice-wait",))
        yield None

    monkeypatch.setattr(module, "TourRecording", FakeRecording)
    monkeypatch.setattr(module, "DemoPresentation", FakePresentation)
    monkeypatch.setattr(module, "OverviewNavigation", FakeNavigation)
    monkeypatch.setattr(module, "show_introduction", fake_introduction)
    monkeypatch.setattr(narration_module, "start_speaking", fake_start_speaking)
    monkeypatch.setattr(narration_module, "finish_speaking", fake_finish_speaking)
    monkeypatch.setattr(module.QCoreApplication, "translate", staticmethod(lambda _ctx, value: value))

    ex = SimpleNamespace(
        selector=selector,
        cancel_requested=False,
        scenario_id="demo.program-overview",
        output=tmp_path,
        parameters={
            "record_video": False,
            "video_fps": "24",
            "show_hints": False,
            "narration_enabled": True,
            "speed_percent": 100,
            "screenshots": False,
        },
        final_evidence={"overview_scenes": []},
        settle=lambda _seconds: None,
        wait=lambda *_args: None,
        defer=lambda *_args, **_kwargs: None,
        screenshot=lambda _name: "",
        progress=SimpleNamespace(emit=lambda *_args: None),
    )

    list(module.program_overview(ex))

    assert events[0] == ("introduction",)
    visible_positions = []
    wait_positions = []
    for scene in module.SCENES:
        visible = events.index(("visible", scene.surface))
        if broken and scene is module.SCENES[1]:
            failure = next(row for row in ex.final_evidence["overview_scenes"] if row["surface"] == scene.surface)
            assert failure["status"] == "failed" and failure["error"] == "Missing scene control"
            assert ex.final_evidence["demo_scene_errors"][0]["continued"] is True
            continue
        presented = next(i for i in range(visible + 1, len(events)) if events[i][0] == "present")
        voice_start = next(i for i in range(presented + 1, len(events)) if events[i][0] == "voice-start")
        voice_wait = next(i for i in range(voice_start + 1, len(events)) if events[i][0] == "voice-wait")
        assert visible < presented < voice_start < voice_wait
        expected_points = [resolve_target(selector, key).objectName() for key in scene.focus]
        actual_points = [event[1] for event in events[voice_start + 1:voice_wait] if event[0] == "point"]
        assert actual_points == expected_points
        from application_test_lab.narration import normalized_text
        from application_test_lab.demonstration_speech import russian_speech_text
        # The built-in score changes choreography, preserving the spoken words.
        assert normalized_text(events[voice_start][1]) == normalized_text(russian_speech_text(scene.speech_text))
        visible_positions.append(visible)
        wait_positions.append(voice_wait)
    assert all(wait < next_visible for wait, next_visible in zip(wait_positions, visible_positions[1:]))
    assert events[-1] == ("record-close",)


def test_program_overview_finish_stops_voice_and_closes_recording(monkeypatch):
    import application_test_lab.program_overview.execution as module
    from application_test_lab.journeys.base import LiveJourneyExecution

    events = []
    monkeypatch.setattr(LiveJourneyExecution, "_finish", lambda self, *args, **kwargs: events.append("base-finish"))
    execution = module.ProgramOverviewExecution.__new__(module.ProgramOverviewExecution)
    execution.done = False
    execution.demo_narration = SimpleNamespace(stop=lambda: events.append("voice-stop"))
    execution.recording = SimpleNamespace(close=lambda: events.append("record-close"))

    execution._finish("cancelled")

    assert events == ["voice-stop", "record-close", "base-finish"]


def test_overview_agent_preview_respects_policy_and_borrowed_workspace(qtbot, monkeypatch):
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QLabel, QPushButton, QWidget, QVBoxLayout
    from ai_agent.chat.transient_images import AgentImageError
    from application_test_lab.program_overview.navigation import OverviewNavigation

    host = QWidget()
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    button = QPushButton(host)
    button.setObjectName("agentAttachCanvasFrame")
    thumbnail = QLabel(host)
    description = QLabel(host)
    for widget in (button, thumbnail, description):
        layout.addWidget(widget)
    host.show()
    attachment = SimpleNamespace(
        isVisible=lambda: True, capture_action=QAction(button), thumbnail=thumbnail,
        description=description, frame=None,
    )
    available = False
    clicked = []

    def require_policy():
        if not available:
            raise AgentImageError("agent.images_disabled")

    def choose_action(ex, window, action, *, present):
        assert present
        clicked.append(action)
        attachment.frame = object()
        yield None

    monkeypatch.setattr("application_test_lab.agent_composer.activate_composer_action", choose_action)

    navigation = object.__new__(OverviewNavigation)
    navigation._agent_window = SimpleNamespace(
        views=SimpleNamespace(frame_attachment=attachment, composer_menu_button=button),
        runtime=SimpleNamespace(_require_canvas_image_policy=require_policy),
    )
    navigation.ex = SimpleNamespace()
    pointed = []

    def point(widget):
        assert widget.isVisible()
        pointed.append(widget)
        yield None

    navigation._point = point
    navigation._agent_window_borrowed = False
    assert _finish(navigation._present_agent())[-1]["action"] == "policy_unavailable"
    assert clicked == [] and attachment.frame is None

    available = True
    navigation._agent_window_borrowed = True
    assert _finish(navigation._present_agent())[-1]["action"] == "borrowed_state_preserved"
    assert clicked == [] and attachment.frame is None

    navigation._agent_window_borrowed = False
    assert _finish(navigation._present_agent())[-1]["action"] == "local_preview"
    assert clicked == [attachment.capture_action] and attachment.frame is not None
    assert pointed[-2:] == [thumbnail, description]


def test_overview_inspector_points_at_source_histogram_and_tabs_during_narration(qtbot):
    from PySide6.QtWidgets import QLabel, QPushButton, QTabWidget, QVBoxLayout, QWidget
    from ui_common.demo_timing import DemoTiming
    from application_test_lab.guided_tour.clock import ActiveClock
    from application_test_lab.program_overview.navigation import OverviewNavigation

    host = QWidget()
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    histogram = QWidget(host)
    QVBoxLayout(histogram)
    source_badge = QLabel(histogram)
    histogram.layout().addWidget(source_badge)
    layout.addWidget(histogram)
    profile_button = QPushButton(host)
    layout.addWidget(profile_button)
    tabs = QTabWidget(host)
    tabs.addTab(QWidget(), "Tone & Profile")
    tabs.addTab(QWidget(), "Compare & Evidence")
    layout.addWidget(tabs)
    host.show()
    histogram.source_badge = source_badge
    inspector = SimpleNamespace(
        histogram_widget=histogram,
        profile_widget=SimpleNamespace(profile_button=profile_button),
        tabs=tabs,
    )
    navigation = object.__new__(OverviewNavigation)
    navigation.selector = SimpleNamespace(image_analysis_widget=inspector)
    points = []

    def point(widget, *, allow_disabled=False):
        assert allow_disabled
        points.append(widget)
        yield None

    navigation._prepared_surface = "inspector"
    navigation.ex = SimpleNamespace(
        selector=navigation.selector, parameters={}, clock=ActiveClock(), cancel_requested=False,
        wait=lambda *_args, **_kwargs: None,
        presentation=SimpleNamespace(point=point, timing=DemoTiming()),
    )
    assert len(_finish(navigation.present("inspector"))) == 3
    assert points == [source_badge, histogram, tabs.tabBar()]

    # An unavailable analysis remains a precise visible target, not its parent.
    histogram.setEnabled(False)
    points.clear()
    _finish(navigation.present("inspector"))
    assert points == [source_badge, histogram, tabs.tabBar()]


def test_overview_runtime_does_not_reopen_or_replace_borrowed_session(qtbot, monkeypatch):
    from PySide6.QtWidgets import QLabel, QMainWindow
    from application_test_lab.program_overview.navigation import OverviewNavigation
    from screen_selector.selector.application import external_tool_service

    window = QMainWindow()
    qtbot.addWidget(window)
    window.title_label = QLabel(window)
    navigation = object.__new__(OverviewNavigation)
    navigation.selector = SimpleNamespace(
        _run_inspection_window=window, action_handler=object(),
    )
    navigation._owned_windows = []
    remembered = []
    navigation._remember_window = remembered.append
    navigation._maximize_host = lambda _window: None
    navigation.ex = SimpleNamespace(settle=lambda _seconds: None)

    def point(widget):
        assert widget is window.title_label
        yield None

    navigation._point = point
    def reopening_borrowed_session(_handler):
        raise AssertionError("borrowed Runtime session reopened")

    monkeypatch.setattr(external_tool_service, "open_run_inspection", reopening_borrowed_session)

    _finish(navigation._show_runtime())

    assert remembered == [window]
    assert navigation._owned_windows == []


def test_overview_hides_previous_auxiliary_window_and_restores_borrowed_state(qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QListWidget, QMainWindow
    from application_test_lab.program_overview.navigation import OverviewNavigation

    selector = QMainWindow()
    main_window = QMainWindow()
    qtbot.addWidget(selector)
    qtbot.addWidget(main_window)
    main_window.nav_list = QListWidget(main_window)
    selector.learning_workspace = SimpleNamespace(active=False)
    selector.sequence_dock_tab_binder = None
    selector.show()
    main_window.show()

    borrowed = QMainWindow(selector, Qt.WindowType.Window)
    borrowed.setGeometry(32, 48, 440, 300)
    borrowed.show()
    QApplication.processEvents()
    original_geometry = borrowed.saveGeometry()
    original_state = borrowed.windowState()
    owned = QMainWindow(selector, Qt.WindowType.Window)

    execution = SimpleNamespace(host=selector)
    execution.set_host = lambda host: setattr(execution, "host", host)
    navigation = object.__new__(OverviewNavigation)
    navigation.ex = execution
    navigation.selector = selector
    navigation.main_window = main_window
    navigation._owned_windows = [owned]
    navigation._window_state = {}
    navigation._tab_state = {}
    navigation._help_mode_state = {}
    navigation._scroll_state = {}
    navigation._splitter_state = {}
    navigation._selector_state = selector.saveState()
    navigation._learning_active = False
    navigation._main_nav_row = -1
    navigation._capture_source_type = None
    navigation._remember_window(borrowed)

    navigation._maximize_host(borrowed)
    assert borrowed.isVisible()
    navigation._maximize_host(owned)
    assert not borrowed.isVisible()
    assert owned.isVisible()
    navigation._activate_selector()
    assert not owned.isVisible()
    assert selector.isVisible() and execution.host is selector

    navigation.close()

    assert borrowed.isVisible()
    assert borrowed.windowState() == original_state
    assert borrowed.saveGeometry() == original_geometry
    assert not owned.isVisible()
