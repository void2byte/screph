"""Real in-window runner lifecycle with borrowed, lightweight Qt windows."""

from types import SimpleNamespace
import subprocess

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDockWidget, QListWidget, QMainWindow, QPushButton, QTabWidget, QWidget

from application_test_lab.demonstrations import demo_plan
from application_test_lab.live_navigation import LiveSetupNavigation
from application_test_lab.live_playback import LivePlaybackController
from application_test_lab.controller import TestLabController as _TestLabController
from application_test_lab.plans import RunPlan
from application_test_lab.runner import ScenarioPlanRunner


def _borrowed_windows(qtbot):
    main, selector = QMainWindow(), QMainWindow()
    qtbot.addWidget(main)
    qtbot.addWidget(selector)
    main.nav_list = QListWidget(main)
    main.setCentralWidget(main.nav_list)
    attrs = (
        "runtime_dependencies_tab", "account_page", "llm_settings_tab",
        "yolo_models_tab", "ide_interaction_tab", "voice_recognition_tab",
        "cv_settings_tab",
    )
    main._page_specs = [{"attr": attr} for attr in attrs]
    main._nav_items = []
    for index, attr in enumerate(attrs):
        main.nav_list.addItem(attr)
        main._nav_items.append((main.nav_list.item(index), index))
    main.nav_list.setCurrentRow(2)
    main._page_widget_for_attr = lambda _attr: None
    selector.active_canvas_view = QWidget(selector)
    selector.setCentralWidget(selector.active_canvas_view)
    selector.capture_tabs = QTabWidget(selector)
    selector.capture_tabs.addTab(QWidget(), "original")
    selector.cv_panel_scroll = QWidget()
    selector.capture_tabs.addTab(selector.cv_panel_scroll, "CV")
    selector.capture_dock = QDockWidget(selector)
    selector.capture_dock.setObjectName("captureDock")
    selector.capture_dock.setWidget(selector.capture_tabs)
    selector.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, selector.capture_dock)
    selector.capture_tabs.setCurrentIndex(0)
    selector.canvas_controller = SimpleNamespace(project_id="user-project", history=["undo-user"])
    selector.settings_manager = SimpleNamespace(values={"theme": "user"})
    selector.screen_capture_widget = SimpleNamespace(
        is_recording=lambda: False, is_media_import_pending=lambda: False)
    selector.frame_service = SimpleNamespace(startup_pending=False)
    selector.screenshot_service = SimpleNamespace(
        is_screenshot_pending=lambda: False
    )
    jobs = SimpleNamespace(is_running=False, cancel=lambda *_: pytest.fail("CV job cancelled"))
    policy = SimpleNamespace(invalidate=lambda: pytest.fail("CV policy invalidated"))
    selector.cv_panel_widget = SimpleNamespace(
        context_ports=SimpleNamespace(jobs=jobs), automatic_compute=policy
    )
    button = QPushButton("User action", selector.active_canvas_view)
    button.setObjectName("userAction")
    button.show()
    # Use a normal on-screen presentation: Qt clamps a default window at (0, 0)
    # on restore so its title bar fits the available screen, even offscreen.
    main.setGeometry(40, 60, 640, 480)
    selector.setGeometry(80, 80, 640, 480)
    main.show()
    selector.show()
    # Let the initial dock/tab layout settle before borrowing its presentation.
    # The runner starts on the next event-loop turn and must restore that same
    # stable layout, rather than the transient geometry immediately after show.
    layout_ready = QTimer(selector)
    layout_ready.setSingleShot(True)
    with qtbot.waitSignal(layout_ready.timeout, timeout=1000):
        layout_ready.start(0)
    return main, selector, jobs, button


def _controller(qtbot, monkeypatch, tmp_path, journey):
    main, selector, jobs, button = _borrowed_windows(qtbot)
    application = SimpleNamespace(main_window=main, voice_session_runtime=None)
    monkeypatch.setattr("application_test_lab.live_playback.current_selector", lambda _app: selector)
    monkeypatch.setattr("application_test_lab.live_playback._setup_journey", journey)
    monkeypatch.setattr(
        subprocess, "Popen", lambda *_args, **_kwargs: pytest.fail("second process started")
    )
    monkeypatch.setattr(
        _TestLabController, "__init__",
        lambda *_args, **_kwargs: pytest.fail("TestLabController instantiated"),
    )
    controller = LivePlaybackController(application, session_root=tmp_path)
    plan = demo_plan(("demo.setup-models-accounts",), {
        "narration_enabled": False, "show_hints": False, "record_video": False,
    })
    return controller, plan, main, selector, jobs, button


def _document_state(selector):
    return (
        selector.canvas_controller.project_id,
        tuple(selector.canvas_controller.history),
        dict(selector.settings_manager.values),
    )


def _show_temporary_view(ex):
    navigation = LiveSetupNavigation(ex)
    ex.navigation = navigation
    navigation.main_window.nav_list.setCurrentRow(4)
    navigation.selector.capture_tabs.setCurrentWidget(navigation.selector.cv_panel_scroll)
    navigation.selector.capture_dock.hide()


def test_complete_restores_borrowed_windows_and_ignores_user_input(qtbot, monkeypatch, tmp_path):
    ready = [False]

    def journey(ex):
        _show_temporary_view(ex)
        yield ex.wait(lambda: ready[0], "test gate", 5)

    controller, plan, main, selector, jobs, button = _controller(qtbot, monkeypatch, tmp_path, journey)
    original = _document_state(selector)
    geometry = selector.saveGeometry()
    state = selector.saveState()
    clicks = []
    button.clicked.connect(lambda: clicks.append(True))
    reports = []
    controller.report_saved.connect(lambda report, _path: reports.append(report))
    controller.run(plan)
    assert isinstance(controller.runner, ScenarioPlanRunner)
    qtbot.waitUntil(lambda: controller.runner._active is not None
                    and controller.runner._active.flow is not None, timeout=5000)
    assert controller.runner._active.read_only
    assert controller.runner._active.scene is None
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert clicks == []
    ready[0] = True
    qtbot.waitUntil(lambda: bool(reports), timeout=5000)
    assert reports[0]["status"] == "passed"
    assert selector.capture_tabs.currentIndex() == 0
    assert selector.capture_dock.isVisible()
    assert main.nav_list.currentRow() == 2
    assert selector.saveGeometry() == geometry
    assert selector.saveState() == state
    assert _document_state(selector) == original
    assert not jobs.is_running
    assert not controller.session.is_process_running
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert clicks == [True]


@pytest.mark.parametrize("outcome", ["cancel", "failure"])
def test_cancel_and_failure_restore_without_touching_user_state(
    qtbot, monkeypatch, tmp_path, outcome,
):
    ready = [False]

    def journey(ex):
        _show_temporary_view(ex)
        if outcome == "failure":
            raise RuntimeError("injected presentation failure")
        yield ex.wait(lambda: ready[0], "test gate", 5)

    controller, plan, main, selector, jobs, button = _controller(
        qtbot, monkeypatch, tmp_path, journey,
    )
    original = _document_state(selector)
    geometry = selector.saveGeometry()
    reports = []
    controller.report_saved.connect(lambda report, _path: reports.append(report))
    controller.run(plan)
    if outcome == "cancel":
        qtbot.waitUntil(lambda: controller.runner._active is not None
                        and controller.runner._active.flow is not None, timeout=5000)
        controller.shutdown()
    qtbot.waitUntil(lambda: bool(reports), timeout=5000)
    assert reports[0]["status"] == ("cancelled" if outcome == "cancel" else "failed")
    assert selector.capture_tabs.currentIndex() == 0
    assert selector.capture_dock.isVisible()
    assert main.nav_list.currentRow() == 2
    assert selector.saveGeometry() == geometry
    assert _document_state(selector) == original
    assert not jobs.is_running
    assert not controller.session.is_process_running
    clicks = []
    button.clicked.connect(lambda: clicks.append(True))
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert clicks == [True]


def test_rejects_unsafe_route_before_runner_creation(qtbot, monkeypatch, tmp_path):
    controller, _plan, _main, _selector, _jobs, _button = _controller(
        qtbot, monkeypatch, tmp_path, lambda ex: iter(()),
    )
    with pytest.raises(ValueError, match="Unsafe demonstration"):
        controller.run(RunPlan(("demo.program-overview",)).validated())
    assert controller.runner is None


def test_active_cv_job_blocks_borrowing_without_cancelling_it(qtbot, monkeypatch, tmp_path):
    controller, plan, _main, _selector, jobs, _button = _controller(
        qtbot, monkeypatch, tmp_path, lambda ex: iter(()),
    )
    jobs.is_running = True
    with pytest.raises(RuntimeError, match="обработка изображения"):
        controller.run(plan)
    assert jobs.is_running
    assert controller.runner is None
