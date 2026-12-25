"""ROS panel checks use an in-memory fake, without importing or starting ROS."""

from dataclasses import dataclass
import ast
import os
from pathlib import Path
import threading

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEvent, QPoint, QTimer, Qt
from PySide6.QtGui import QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QWidget

from ros_integration.settings_schema import RosConfig
from ros_integration.ui.dialog import RosIntegrationDialog


@pytest.fixture(autouse=True)
def selected_project_metadata_for_in_memory_ui(monkeypatch):
    from ros_integration.ui import subjects

    capture = subjects.capture_saved_project_selection

    def selected(path, read_subjects):
        if Path(path).is_file():
            return capture(path, read_subjects)
        # These UI cases use an injected in-memory subject catalog. Model its
        # selected-file receipt too; persistence regressions use actual files.
        return subjects.SavedProjectSelection(str(path), "ui_fixture_project", tuple(read_subjects(path)), None)

    monkeypatch.setattr(subjects, "capture_saved_project_selection", selected)


@dataclass(frozen=True)
class Frame:
    image: object
    header: dict
    metadata: dict


class FakeService:
    def __init__(self, config=None):
        self.config = config or RosConfig()
        self.cleanup_complete = True
        self.connected = False
        self.cleanup_error_code = ""
        self.calls = []
        self.frames = []
        self.last_frame = None
        self.connect_error = False
        self.capture_entered = threading.Event()
        self.capture_release = None
        self.evaluate_release = None
        self.configure_thread = None
        self.operation_threads = []
        self.fail_stop_once = False
        self.receive_error = False

    def _call(self, name):
        self.calls.append(name)
        self.operation_threads.append(threading.get_ident())

    def configure(self, config):
        self.configure_thread = threading.get_ident()
        self.config = config
        self.calls.append("configure")

    def prepare_connection(self):
        return 1

    def connect(self, *, admission):
        assert admission == 1
        self._call("connect")
        if self.connect_error:
            raise RuntimeError("external ROS Python unavailable")
        self.cleanup_complete = False
        self.connected = True
        return {"ros_distro": "test"}

    def disconnect(self):
        self._call("disconnect")
        self.connected = False
        self.cleanup_complete = True

    def request_stop(self):
        self.calls.append("request_stop")
        self.connected = False
        if self.fail_stop_once:
            self.fail_stop_once = False
            self.cleanup_complete = False
            self.cleanup_error_code = "ros_bridge_cleanup_failed"
            return
        self.cleanup_complete = True
        self.cleanup_error_code = ""
        if self.capture_release is not None:
            self.capture_release.set()
        if self.evaluate_release is not None:
            self.evaluate_release.set()

    def topics(self):
        self._call("topics")
        return [{"name": "/camera/image_raw", "types": ["sensor_msgs/msg/Image"]}]

    def capture_once(self):
        self._call("capture_once")
        self.capture_entered.set()
        if self.capture_release is not None:
            assert self.capture_release.wait(3)
        self.last_frame = make_frame()
        return self.last_frame

    def start_live(self):
        self._call("start_live")

    def stop_live(self):
        self._call("stop_live")
        self.connected = False
        self.cleanup_complete = True

    def next_frame(self):
        self.calls.append("next_frame")
        self.operation_threads.append(threading.get_ident())
        if self.receive_error:
            raise RuntimeError("ros_not_connected")
        return self.frames.pop(0) if self.frames else None

    def evaluate_and_publish(self, frame):
        self._call("evaluate_and_publish")
        if self.evaluate_release is not None:
            assert self.evaluate_release.wait(3)
        return {"published": True}

    def publish_frame(self, frame):
        self._call("publish_frame")
        return {"published": True}


def make_frame():
    return Frame(np.zeros((24, 32, 3), dtype=np.uint8),
                 {"sec": 12, "nanosec": 34, "frame_id": "camera"}, {})


def make_dialog(qtbot, config=None, **kwargs):
    service = FakeService(config)
    kwargs.setdefault("list_subjects", lambda _path: [{"id": "target", "label": "Зона контроля"}])
    dialog = RosIntegrationDialog(settings_manager=None, service=service, **kwargs)
    qtbot.addWidget(dialog, before_close_func=lambda owned: drain_test_dialog(qtbot, owned))
    dialog.show()
    qtbot.waitUntil(lambda: not dialog.jobs.is_running)
    return dialog, service


def click_and_wait(qtbot, dialog, button):
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not dialog.jobs.is_running, timeout=4000)


def enable_cv(qtbot, dialog):
    # The layout's unused right half is not the checkbox's native hit target.
    control = dialog.evaluate_checkbox
    qtbot.mouseClick(control, Qt.MouseButton.LeftButton, pos=QPoint(8, control.height() // 2))
    assert control.isChecked()


def connect(qtbot, dialog):
    click_and_wait(qtbot, dialog, dialog.connect_button)
    assert dialog._connected


def drain_test_dialog(qtbot, dialog):
    """Assertion failures must still drain owned jobs before pytest-qt closes."""
    dialog.cleanup()
    for name in ("capture_release", "evaluate_release"):
        release = getattr(dialog.service, name, None)
        if release is not None:
            release.set()
    qtbot.waitUntil(lambda: dialog.cleanup_complete, timeout=4000)


def close_ros_with_active_tasks(qtbot, dialog, *, expected_name="applicationShutdownTasks"):
    """Answer this owned window's real close prompt inside its modal event loop."""
    accepted = []
    errors = []
    def accept_owned_prompt():
        prompt = QApplication.activeModalWidget()
        owned = isinstance(prompt, QMessageBox) and prompt.parentWidget() is dialog
        try:
            if not owned or prompt.objectName() != expected_name:
                raise AssertionError("Expected this ROS window's task confirmation")
            button = next(button for button in prompt.buttons()
                          if prompt.buttonRole(button) == QMessageBox.ButtonRole.AcceptRole)
            detail = prompt.informativeText()
            qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
            accepted.append(detail)
        except Exception as error:
            errors.append(error)
        finally:
            # Never raise inside the modal loop: reject this owned prompt first.
            if owned and not accepted:
                prompt.reject()
    timer = QTimer(dialog)
    timer.setSingleShot(True)
    timer.timeout.connect(accept_owned_prompt)
    timer.start(0)
    try:
        dialog.close()
    finally:
        timer.stop()
        timer.deleteLater()
    assert not errors, str(errors[0]) if errors else ""
    assert accepted and accepted[0]
    qtbot.waitUntil(lambda: dialog.cleanup_complete, timeout=4000)
    return accepted[0]


def test_connect_applies_draft_and_loads_topics_with_settings_write_on_gui_thread(qtbot):
    dialog, service = make_dialog(qtbot)
    assert dialog.mode.currentData() == "codegen"
    assert not dialog.connect_button.isEnabled()
    assert dialog.codegen_button.isEnabled()
    assert not dialog.python.isVisible()
    assert not dialog.frames_splitter.isVisible()
    assert "connect" not in service.calls
    dialog.mode.setCurrentIndex(dialog.mode.findData("exchange"))
    dialog.python.setText("C:/ROS/python.exe")
    assert dialog.connect_button.isEnabled()
    connect(qtbot, dialog)
    assert service.config.mode == "exchange"
    assert service.calls == ["disconnect", "configure", "connect", "topics"]
    assert service.configure_thread == threading.get_ident()
    assert service.operation_threads[0] != threading.get_ident()
    assert not dialog.connect_button.isEnabled()
    assert dialog.graph.topLevelItemCount() == 1
    dialog.close()
    qtbot.waitUntil(lambda: dialog.cleanup_complete)


def test_snapshot_preview_needs_explicit_capture_and_publish(qtbot):
    delivered = []
    dialog, service = make_dialog(qtbot, RosConfig(mode="exchange"), deliver_frame=delivered.append)
    connect(qtbot, dialog)
    click_and_wait(qtbot, dialog, dialog.graph_button)
    assert dialog.graph.topLevelItem(0).text(0) == "/camera/image_raw"
    assert dialog.graph.columnCount() == 2
    click_and_wait(qtbot, dialog, dialog.snapshot_button)
    assert dialog.preview.pixmap() is not None
    assert "32 × 24" in dialog.frame_info.text()
    assert delivered == []
    assert "publish_frame" not in service.calls
    qtbot.mouseClick(dialog.capture_button, Qt.MouseButton.LeftButton)
    assert delivered == [service.last_frame]
    click_and_wait(qtbot, dialog, dialog.publish_button)
    assert service.calls.count("publish_frame") == 1
    dialog.close()
    qtbot.waitUntil(lambda: dialog.cleanup_complete)


def test_live_receives_without_evaluation_until_user_enables_it(qtbot):
    config = RosConfig(mode="live", project_path="scene.screph", subject_id="target")
    dialog, service = make_dialog(qtbot, config)
    connect(qtbot, dialog)
    assert not dialog.evaluate_checkbox.isChecked()
    click_and_wait(qtbot, dialog, dialog.start_button)
    service.frames.append(make_frame())
    qtbot.waitUntil(lambda: dialog._received == 1)
    assert all(identity != threading.get_ident() for identity in service.operation_threads)
    assert "evaluate_and_publish" not in service.calls
    enable_cv(qtbot, dialog)
    service.frames.append(make_frame())
    qtbot.waitUntil(lambda: "evaluate_and_publish" in service.calls)
    qtbot.waitUntil(lambda: not dialog.jobs.is_running)
    click_and_wait(qtbot, dialog, dialog.stop_button)
    assert not dialog._live
    assert not dialog._connected
    assert not dialog.poll_timer.isActive()
    assert not dialog.evaluate_checkbox.isChecked()
    connect(qtbot, dialog)
    click_and_wait(qtbot, dialog, dialog.start_button)
    service.frames.append(make_frame())
    qtbot.waitUntil(lambda: dialog._received == 1)
    assert service.calls.count("evaluate_and_publish") == 1
    click_and_wait(qtbot, dialog, dialog.stop_button)
    dialog.close()
    qtbot.waitUntil(lambda: dialog.cleanup_complete)


def test_large_observation_does_not_expand_status_or_render_payload(qtbot):
    dialog, _service = make_dialog(qtbot, RosConfig(mode="live"))
    dialog._run("evaluate", lambda: {"observation": "x" * (1024 * 1024)})
    qtbot.waitUntil(lambda: not dialog.jobs.is_running)
    assert dialog.status_label.text() == "Результат обработки передан в ROS"
    dialog.close()
    qtbot.waitUntil(lambda: dialog.cleanup_complete)


def test_cv_error_remains_visible_while_preview_continues(qtbot):
    config = RosConfig(mode="live", project_path="scene.screph", subject_id="target")
    dialog, service = make_dialog(qtbot, config)
    connect(qtbot, dialog)
    click_and_wait(qtbot, dialog, dialog.start_button)
    def fail_cv(_frame):
        raise RuntimeError("ros.cv_execution_failed")
    service.evaluate_and_publish = fail_cv
    enable_cv(qtbot, dialog)
    service.frames.append(make_frame())
    qtbot.waitUntil(lambda: "Схема не выполнилась" in dialog.status_label.text())
    assert not dialog.evaluate_checkbox.isChecked()
    error = dialog.status_label.text()
    service.frames.append(make_frame())
    qtbot.waitUntil(lambda: dialog._received == 2)
    assert dialog.status_label.text() == error
    assert "Кадров: 2" in dialog.connection_label.text()
    assert dialog._live and dialog._connected
    click_and_wait(qtbot, dialog, dialog.stop_button)
    dialog.close()
    qtbot.waitUntil(lambda: dialog.cleanup_complete)


def test_topic_choice_rejects_wrong_type_and_reconnects_in_one_action(qtbot):
    dialog, service = make_dialog(qtbot, RosConfig(mode="exchange"))
    service.topics = lambda: [
        {"name": "/events", "types": ["std_msgs/msg/String"]},
        {"name": "/inspection/image", "types": ["sensor_msgs/msg/Image"]},
    ]
    connect(qtbot, dialog)
    wrong, image = dialog.graph.topLevelItem(0), dialog.graph.topLevelItem(1)
    dialog.graph.setCurrentItem(wrong)
    assert not dialog.topic_button.isEnabled()
    dialog.graph.itemDoubleClicked.emit(wrong, 0)
    assert dialog.input_topic.text() == "/camera/image_raw"
    dialog.graph.setCurrentItem(image)
    qtbot.mouseClick(dialog.topic_button, Qt.MouseButton.LeftButton)
    assert dialog.input_topic.text() == "/inspection/image"
    assert "переподключить" in dialog.connect_button.text()
    connect(qtbot, dialog)
    assert service.config.input_topic == "/inspection/image"
    assert service.calls.count("connect") == 2
    assert service.calls.count("disconnect") == 1
    dialog.close()
    qtbot.waitUntil(lambda: dialog.cleanup_complete)


def test_snapshot_can_be_cancelled_without_late_preview(qtbot):
    dialog, service = make_dialog(qtbot, RosConfig(mode="exchange"))
    connect(qtbot, dialog)
    service.capture_release = threading.Event()
    qtbot.mouseClick(dialog.snapshot_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(service.capture_entered.is_set)
    assert dialog.disconnect_button.isEnabled()
    assert dialog.disconnect_button.text() == "Отменить"
    click_and_wait(qtbot, dialog, dialog.disconnect_button)
    assert not dialog._connected and dialog._frame is None
    assert "request_stop" in service.calls
    assert dialog.connect_button.isEnabled()
    dialog.close()
    qtbot.waitUntil(lambda: dialog.cleanup_complete)


def test_single_saved_subject_is_selected_automatically(qtbot):
    config = RosConfig(mode="live", project_path="scene.screph")
    dialog, service = make_dialog(qtbot, config)
    assert dialog.subject_id.currentText() == "Зона контроля"
    assert dialog.draft_config().subject_id == "target"
    connect(qtbot, dialog)
    assert service.config.subject_id == "target"
    assert dialog.evaluate_checkbox.isEnabled()
    dialog.close()
    qtbot.waitUntil(lambda: dialog.cleanup_complete)


def test_live_stop_remains_available_during_evaluation(qtbot):
    config = RosConfig(mode="live", project_path="scene.screph", subject_id="target")
    dialog, service = make_dialog(qtbot, config)
    connect(qtbot, dialog)
    click_and_wait(qtbot, dialog, dialog.start_button)
    service.evaluate_release = threading.Event()
    enable_cv(qtbot, dialog)
    service.frames.append(make_frame())
    qtbot.waitUntil(lambda: "evaluate_and_publish" in service.calls)
    assert dialog.jobs.is_running
    assert dialog.stop_button.isEnabled()
    qtbot.mouseClick(dialog.stop_button, Qt.MouseButton.LeftButton)
    assert "request_stop" in service.calls
    assert not dialog._live
    qtbot.waitUntil(lambda: not dialog.jobs.is_running)
    assert not dialog._connected
    dialog.close()
    qtbot.waitUntil(lambda: dialog.cleanup_complete)


@pytest.mark.parametrize("action", ["stop", "close"])
def test_live_stop_classifies_cooperative_cv_cancellation_without_failure_log(qtbot, monkeypatch, caplog, action):
    from runtime.qt_jobs import JobStatus
    config = RosConfig(mode="live", project_path="scene.screph", subject_id="target")
    dialog, service = make_dialog(qtbot, config)
    connect(qtbot, dialog)
    click_and_wait(qtbot, dialog, dialog.start_button)
    service.evaluate_release = threading.Event()
    entered = threading.Event()
    def evaluate(_frame):
        entered.set()
        assert service.evaluate_release.wait(3)
        # Actual CV adapter maps its InterruptedError checkpoint to this code.
        raise ValueError("ros.cv_cancelled")
    monkeypatch.setattr(service, "evaluate_and_publish", evaluate)
    results = []
    dialog.jobs.finished.connect(results.append)
    enable_cv(qtbot, dialog)
    service.frames.append(make_frame())
    qtbot.waitUntil(entered.is_set)
    if action == "stop":
        qtbot.mouseClick(dialog.stop_button, Qt.MouseButton.LeftButton)
    else:
        assert "ROS" in close_ros_with_active_tasks(qtbot, dialog)
    qtbot.waitUntil(lambda: not dialog.jobs.is_running)
    evaluations = [result for result in results if result.request.operation == "ros.evaluate"]
    assert len(evaluations) == 1
    assert evaluations[0].status == JobStatus.CANCELLED
    assert not any("Background job failed" in record.message for record in caplog.records)
    assert dialog._published == 0
    assert not service.connected and not dialog.evaluate_checkbox.isChecked()
    dialog.close()
    qtbot.waitUntil(lambda: dialog.cleanup_complete)


@pytest.mark.parametrize(("cancel", "message"), [(False, "ros.cv_cancelled"), (True, "actual_cv_failure")])
def test_ros_worker_preserves_failure_unless_both_stop_and_known_code(qtbot, caplog, cancel, message):
    from runtime.qt_jobs import JobStatus
    dialog, service = make_dialog(qtbot)
    entered = threading.Event()
    service.evaluate_release = threading.Event()
    def fail():
        entered.set()
        assert service.evaluate_release.wait(3)
        raise ValueError(message)
    results = []
    dialog.jobs.finished.connect(results.append)
    dialog._run("evaluate", fail)
    qtbot.waitUntil(entered.is_set)
    if cancel:
        dialog._cancel_bridge()
    else:
        service.evaluate_release.set()
    qtbot.waitUntil(lambda: not dialog.jobs.is_running)
    assert results[-1].status == JobStatus.FAILED
    assert any("Background job failed" in record.message for record in caplog.records)
    dialog.close()
    qtbot.waitUntil(lambda: dialog.cleanup_complete)


def test_ros_live_close_accepts_real_prompt_and_drains_without_forcing_process(qtbot):
    dialog, service = make_dialog(qtbot, RosConfig(mode="live"))
    connect(qtbot, dialog)
    click_and_wait(qtbot, dialog, dialog.start_button)
    assert dialog._live
    assert "ROS" in close_ros_with_active_tasks(qtbot, dialog)
    assert "request_stop" in service.calls
    assert service.cleanup_complete
    assert not dialog.jobs.is_running and not dialog.poll_timer.isActive()
    assert not dialog.isVisible()


def test_ros_close_prompt_mismatch_unwinds_without_accepting_or_stopping(qtbot):
    dialog, service = make_dialog(qtbot, RosConfig(mode="live"))
    connect(qtbot, dialog)
    click_and_wait(qtbot, dialog, dialog.start_button)
    with pytest.raises(AssertionError, match="Expected this ROS window"):
        close_ros_with_active_tasks(qtbot, dialog, expected_name="unexpected-test-prompt")
    assert dialog.isVisible() and service.connected
    assert "request_stop" not in service.calls
    close_ros_with_active_tasks(qtbot, dialog)


def test_ros_failure_teardown_drains_live_job_before_pytest_close(qtbot):
    dialog, service = make_dialog(qtbot, RosConfig(mode="exchange"))
    connect(qtbot, dialog)
    service.capture_release = threading.Event()
    qtbot.mouseClick(dialog.snapshot_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(service.capture_entered.is_set)
    with pytest.raises(AssertionError, match="simulated test failure"):
        try:
            raise AssertionError("simulated test failure")
        finally:
            drain_test_dialog(qtbot, dialog)
    assert service.cleanup_complete and not dialog.jobs.is_running
    assert not dialog.isVisible()


def test_live_receive_eof_stops_polling_and_requests_cleanup(qtbot):
    dialog, service = make_dialog(qtbot, RosConfig(mode="live"))
    connect(qtbot, dialog)
    service.receive_error = True
    click_and_wait(qtbot, dialog, dialog.start_button)
    qtbot.waitUntil(lambda: not dialog._live)
    assert not dialog._connected
    assert not dialog.poll_timer.isActive()
    assert "request_stop" in service.calls
    assert service.calls.count("next_frame") == 1
    assert "Сначала подключите" in dialog.status_label.text()
    dialog.close()
    qtbot.waitUntil(lambda: dialog.cleanup_complete)


def test_uncertain_subscription_error_updates_disconnected_controls(qtbot):
    dialog, service = make_dialog(qtbot, RosConfig(mode="exchange"))
    connect(qtbot, dialog)
    def timed_out_snapshot():
        service.request_stop()
        raise RuntimeError("ROS subscription timed out")
    service.capture_once = timed_out_snapshot
    click_and_wait(qtbot, dialog, dialog.snapshot_button)
    qtbot.waitUntil(lambda: service.cleanup_complete and not dialog.close_timer.isActive())
    assert not dialog._connected and not dialog._live
    assert dialog.connect_button.isEnabled()
    assert not dialog.snapshot_button.isEnabled()
    assert "timed out" in dialog.status_label.text()
    dialog.close()
    qtbot.waitUntil(lambda: dialog.cleanup_complete)


def test_close_during_job_stops_child_and_waits_for_native_thread(qtbot, monkeypatch):
    dialog, service = make_dialog(qtbot, RosConfig(mode="exchange"))
    connect(qtbot, dialog)
    service.capture_release = threading.Event()
    qtbot.mouseClick(dialog.snapshot_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(service.capture_entered.is_set)
    # Exercise the standard shutdown admission with an affirmative user answer.
    monkeypatch.setattr(dialog._barrier, "_ask_task_confirmation", lambda *_args: True)
    dialog.close()
    assert "request_stop" in service.calls
    qtbot.waitUntil(lambda: dialog.cleanup_complete)
    assert not dialog.jobs.is_running
    assert dialog._frame is None  # Late cancelled snapshot cannot update the hidden panel.


def test_failure_returns_controls_and_language_change_keeps_identity(qtbot):
    dialog, service = make_dialog(qtbot, RosConfig(mode="exchange"))
    service.connect_error = True
    click_and_wait(qtbot, dialog, dialog.connect_button)
    assert not dialog._connected
    assert dialog.connect_button.isEnabled()
    assert "external ROS Python unavailable" in dialog.status_label.text()
    QApplication.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
    assert dialog.mode.currentData() == "exchange"
    assert dialog.connect_button.objectName() == "rosConnect"
    assert dialog.preview.accessibleName()
    dialog.close()
    qtbot.waitUntil(lambda: dialog.cleanup_complete)


def test_codegen_uses_new_destination_without_connecting_ros(qtbot, monkeypatch, tmp_path):
    exports = []
    def export(config, destination):
        exports.append((config, destination))
        return {"path": str(destination)}
    dialog, service = make_dialog(qtbot, export_workspace=export)
    existing = tmp_path / "existing"
    existing.mkdir()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(existing), ""))
    qtbot.mouseClick(dialog.codegen_button, Qt.MouseButton.LeftButton)
    assert exports == []
    destination = tmp_path / "new-workspace"
    qtbot.mouseClick(dialog.advanced_button, Qt.MouseButton.LeftButton)
    assert dialog.input_topic.isVisible() and dialog.result_topic.isVisible()
    dialog.input_topic.setText("/inspection/image")
    dialog.domain.setValue(21)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(destination), ""))
    click_and_wait(qtbot, dialog, dialog.codegen_button)
    assert exports == [(RosConfig(input_topic="/inspection/image", domain_id=21), destination)]
    assert "connect" not in service.calls
    assert "Рабочая папка подготовлена" in dialog.status_label.text()
    dialog.close()
    qtbot.waitUntil(lambda: dialog.cleanup_complete)


def test_real_launcher_codegen_lifecycle_does_not_construct_ros_bridge(qtbot, monkeypatch):
    from ros_integration.ui.launcher import open_dialog, shutdown
    from ros_integration.service import RosIntegrationService

    def forbidden_factory(*_args, **_kwargs):
        pytest.fail("Codegen UI must not construct a ROS bridge")

    original_init = RosIntegrationService.__init__

    def instrumented_init(service, manager):
        original_init(service, manager, client_factory=forbidden_factory)

    monkeypatch.setattr(RosIntegrationService, "__init__", instrumented_init)
    host = QWidget()
    host.settings_manager = None
    qtbot.addWidget(host)
    dialog = open_dialog(host)
    assert dialog.parentWidget() is host
    assert dialog.service.config.mode == "codegen"
    assert open_dialog(host) is dialog
    shutdown(host)
    qtbot.waitUntil(lambda: dialog.cleanup_complete)
    replacement = open_dialog(host)
    assert replacement is not dialog
    assert replacement.service.config.mode == "codegen"
    shutdown(host)
    qtbot.waitUntil(lambda: replacement.cleanup_complete)


def test_main_window_ros_settings_and_final_cleanup_use_module_owner():
    source = Path(__file__).resolve().parents[1] / "gui" / "main_window.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    window = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "MainWindow")
    methods = {node.name: node for node in window.body if isinstance(node, ast.FunctionDef)}
    setup = ast.unparse(methods["setup_ui"])
    cleanup = ast.unparse(methods["cleanup"])
    assert "ros_integration_action" not in setup
    assert "ros_settings_tab" in ast.unparse(methods["_build_page_specs"])
    assert "from ros_integration.ui.settings_page import RosSettingsPage" in ast.unparse(methods["_create_ros_settings_tab"])
    assert "from ros_integration.ui.launcher import shutdown as shutdown_ros" in cleanup
    assert "shutdown_ros(self)" in cleanup


def test_embedded_settings_export_local_launcher_without_starting_ros(qtbot, monkeypatch, tmp_path):
    import json
    from PySide6.QtCore import QObject, Signal
    from ros_integration.ui.settings_page import RosSettingsPage

    class Translation(QObject):
        language_changed = Signal(str)

    translator = Translation()
    monkeypatch.setattr("gui.base_tab.get_translation_manager", lambda *_args: translator)
    service = FakeService()
    page = RosSettingsPage(None, service=service)
    qtbot.addWidget(page, before_close_func=lambda _: drain_test_dialog(qtbot, page.panel))
    page.show()
    panel = page.panel
    assert not panel.isWindow()
    assert not panel.close_button.isVisible()
    assert not panel.codegen_button.isVisible()
    # Authored node input may be saved to a project even in codegen mode;
    # the write target must never be a hidden stale global path.
    assert panel.project_path.isVisible()
    assert panel.author_group.isVisible()
    assert service.calls == []
    panel.screph_executable.setText("C:/Programs With Spaces/python.exe")
    panel.screph_arguments.setPlainText("C:/My Project/main.py\n--debug")
    click_and_wait(qtbot, panel, panel.apply_button)
    assert service.config.screph_arguments == ["C:/My Project/main.py", "--debug"]
    destination = tmp_path / "local-author.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(destination), "JSON"))
    qtbot.mouseClick(panel.author_export_button, Qt.MouseButton.LeftButton)
    payload = json.loads(destination.read_text(encoding="utf-8"))
    assert payload == {
        "schema": "screph.ros.author-launch.v1",
        "executable": "C:/Programs With Spaces/python.exe",
        "arguments": ["C:/My Project/main.py", "--debug"],
    }
    assert "connect" not in service.calls
    assert "project_path" not in payload
    panel.mode.setCurrentIndex(panel.mode.findData("live"))
    assert panel.project_path.isVisible()


def test_saved_subject_readable_selection_preserves_internal_id(qtbot):
    subjects = [{"id": "target-123", "label": "Зона контроля"}]
    config = RosConfig(mode="live", project_path="scene.screph", subject_id="target-123")
    dialog, service = make_dialog(qtbot, config, list_subjects=lambda _path: subjects)
    assert dialog.subject_id.currentText() == "Зона контроля"
    assert dialog.draft_config().subject_id == "target-123"
    assert not dialog._dirty()
    dialog.subject_id.setEditText("manual-id")
    assert dialog.draft_config().subject_id == "manual-id"
    dialog.close()
    qtbot.waitUntil(lambda: dialog.cleanup_complete)


def test_agent_ros_projection_updates_dependent_run_membership(qtbot):
    from types import SimpleNamespace
    from ros_integration.ui.settings_binding import bind_ros

    runs = lambda identity: [{"id": "run:" + identity, "run_id": identity, "methods": ["canny"]}]
    subjects = [{"id": "A", "label": "Object A", "code_subjects": runs("a")},
                {"id": "B", "label": "Object B", "code_subjects": runs("b")}]
    config = RosConfig(project_path="first.json", subject_id="A", code_subject_id="run:a")
    dialog, service = make_dialog(qtbot, config, list_subjects=lambda _: subjects)
    refreshes = []
    binding = bind_ros(SimpleNamespace(panel=dialog, refresh_subjects_when_idle=lambda: refreshes.append(True)))
    patch = {"ros_integration.subject_id": "B", "ros_integration.code_subject_id": "run:b"}
    binding.validate_projection(patch)
    binding.sync(patch)
    assert dialog.draft_config().subject_id == "B"
    assert dialog.draft_config().code_subject_id == "run:b"
    assert [dialog.code_subject_id.itemData(i) for i in range(dialog.code_subject_id.count())] == ["run:b"]
    binding.sync({"ros_integration.project_path": "second.json"})
    assert dialog._subject_rows == [] and refreshes == [True]
    assert dialog.draft_config().code_subject_id == "run:b"
    assert not dialog._code_selection_valid
    assert service.config == config and service.calls == []


def test_settings_reload_during_live_keeps_admitted_config_and_refreshes_after_stop(qtbot, monkeypatch):
    from PySide6.QtCore import QObject, Signal
    from ros_integration.ui.settings_page import RosSettingsPage

    class Translation(QObject):
        language_changed = Signal(str)

    translator = Translation()
    monkeypatch.setattr("gui.base_tab.get_translation_manager", lambda *_args: translator)
    old = RosConfig(mode="live")
    new = RosConfig(mode="live", project_path="new.json", subject_id="B", code_subject_id="run:b")
    monkeypatch.setattr("ros_integration.ui.settings_page.read_config", lambda _: new)
    service = FakeService(old)
    page = RosSettingsPage(None, service=service)
    qtbot.addWidget(page, before_close_func=lambda _: drain_test_dialog(qtbot, page.panel))
    requested = []
    page.panel._list_subjects = lambda path: requested.append(path) or [
        {"id": "B", "label": "Object B", "code_subjects": [{"id": "run:b", "run_id": "b", "methods": ["canny"]}]}]
    page.panel._live = True
    page.load_config()
    assert page.panel.draft_config() == new
    assert service.config == old and requested == []
    assert page._subjects_reload_pending
    assert not page.panel.evaluate_checkbox.isChecked()
    page.panel._stop_live()
    qtbot.waitUntil(lambda: not page.panel.jobs.is_running and not page._subjects_reload_pending)
    assert requested == ["new.json"]
    assert page.panel.draft_config() == new and page.panel._code_selection_valid
    assert service.calls == ["stop_live"]


def test_code_run_choice_is_explicit_for_multiple_and_invalidated_on_refresh(qtbot):
    first = {"id": "run:run_cv_result__20261011_053638_394841",
             "run_id": "run_cv_result__20261011_053638_394841", "methods": ["contours_detect"]}
    second = {"id": "run:run_cv_result__20261011_053741_152867",
              "run_id": "run_cv_result__20261011_053741_152867", "methods": ["contours_detect"]}
    subjects = [{"id": "target", "label": "Втулки", "code_subjects": [first, second]}]
    dialog, _service = make_dialog(qtbot, RosConfig(project_path="saved.json", subject_id="target"),
                                    list_subjects=lambda _path: subjects)
    assert dialog.code_subject_id.objectName() == "rosCodeSubjectId"
    assert dialog.code_subject_id.isVisible()
    assert dialog.code_subject_id.currentIndex() == -1
    assert not dialog.codegen_button.isEnabled()
    assert "05:37:41" in dialog.code_subject_id.itemText(1)
    assert "contours_detect" not in dialog.code_subject_id.itemText(1)
    dialog.code_subject_id.setCurrentIndex(dialog.code_subject_id.findData(second["id"]))
    assert dialog.draft_config().code_subject_id == second["id"]
    assert dialog.draft_config().subject_id == "target"
    assert dialog.codegen_button.isEnabled()
    subjects[0]["code_subjects"] = [first]
    click_and_wait(qtbot, dialog, dialog.subject_refresh)
    assert dialog.draft_config().code_subject_id == second["id"]
    assert not dialog.codegen_button.isEnabled()
    dialog.code_subject_id.setCurrentIndex(dialog.code_subject_id.findData(first["id"]))
    assert dialog.codegen_button.isEnabled()
    dialog.project_path.setText("other.json")
    assert dialog.code_subject_id.count() == 0
    assert dialog.draft_config().code_subject_id == ""


def test_code_run_choice_restores_saved_exact_run_and_single_can_autoselect(qtbot):
    runs = [{"id": "run:first", "run_id": "first", "methods": ["canny"]},
            {"id": "run:second", "run_id": "second", "methods": ["contours_detect"]}]
    subjects = [{"id": "target", "label": "Втулки", "code_subjects": runs},
                {"id": "other", "label": "Втулки", "code_subjects": [runs[0]]}]
    config = RosConfig(project_path="saved.json", subject_id="target", code_subject_id="run:second")
    dialog, _service = make_dialog(qtbot, config, list_subjects=lambda _path: subjects)
    assert dialog.draft_config() == config
    QApplication.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
    assert dialog.draft_config() == config
    dialog.subject_id.setCurrentIndex(dialog.subject_id.findData("other"))
    assert dialog.draft_config().subject_id == "other"
    assert dialog.draft_config().code_subject_id == "run:first"


def test_code_run_retranslation_does_not_disable_live_cv(qtbot):
    config = RosConfig(mode="live", project_path="saved.json", subject_id="target")
    dialog, _service = make_dialog(qtbot, config)
    dialog.evaluate_checkbox.setChecked(True)
    QApplication.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
    assert dialog.evaluate_checkbox.isChecked()


def test_failed_close_retains_owner_and_visible_retry_until_recovery(qtbot):
    dialog, service = make_dialog(qtbot)
    service.fail_stop_once = True
    dialog.close()
    qtbot.waitUntil(lambda: dialog._cleanup_notice.dialog is not None)
    notice = dialog._cleanup_notice.dialog
    assert notice.isVisible()
    assert not dialog.cleanup_complete
    assert "ros_bridge_cleanup_failed" in notice.message.text()
    qtbot.mouseClick(notice.retry_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.cleanup_complete)
    assert service.calls.count("request_stop") == 2
    assert dialog._cleanup_notice.dialog is None


@pytest.fixture(params=["light", "dark"])
def ros_review_theme(qapp, request):
    from gui.theme import apply_global_theme
    palette, style, sheet = QPalette(qapp.palette()), qapp.style().objectName(), qapp.styleSheet()
    font = QFont(qapp.font())
    # Offscreen Windows does not enumerate installed fonts reliably. Register
    # the application font before QSS resolves fonts for child widgets.
    font_path = Path("C:/Windows/Fonts/segoeui.ttf")
    if font_path.exists():
        assert QFontDatabase.addApplicationFont(str(font_path)) >= 0
        qapp.setFont(QFont("Segoe UI", 9))
    class Settings:
        def get_setting(self, _key, _default=None):
            return request.param
    apply_global_theme(qapp, Settings())
    yield request.param
    qapp.setStyle(style)
    qapp.setPalette(palette)
    qapp.setStyleSheet(sheet)
    qapp.setFont(font)


@pytest.mark.parametrize("mode", ["codegen", "exchange", "live"])
def test_ros_dialog_review_screenshot(qtbot, mode, ros_review_theme):
    config = RosConfig(mode=mode, python_executable="C:/ROS/Jazzy/python.exe",
                       project_path="C:/Projects/inspection/scene.screph", subject_id="target")
    dialog, _service = make_dialog(qtbot, config)
    font_path = Path("C:/Windows/Fonts/segoeui.ttf")
    if font_path.exists():
        assert QFontDatabase.addApplicationFont(str(font_path)) >= 0
        dialog.setFont(QFont("Segoe UI", 9))
    qtbot.waitExposed(dialog)
    if mode != "codegen":
        connect(qtbot, dialog)
        click_and_wait(qtbot, dialog, dialog.graph_button)
        click_and_wait(qtbot, dialog, dialog.snapshot_button)
    output = Path(__file__).resolve().parents[1] / ".tmp" / "ros_ui_review"
    output.mkdir(parents=True, exist_ok=True)
    assert dialog.grab().save(str(output / (mode + "-" + ros_review_theme + ".png")))
    assert dialog.codegen_button.geometry().width() >= dialog.codegen_button.minimumSizeHint().width()
    assert dialog.subject_refresh.isVisible() == (mode != "exchange")
    qtbot.mouseClick(dialog.advanced_button, Qt.MouseButton.LeftButton)
    QApplication.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
    QApplication.processEvents()
    assert dialog.domain.isVisible() and dialog.qos.isVisible()
    assert dialog.image_topic.isVisible() and dialog.result_topic.isVisible()
    for control in (dialog.connect_button, dialog.stop_button, dialog.evaluate_checkbox, dialog.close_button):
        if control.isVisible():
            assert control.width() >= control.minimumSizeHint().width()
    assert dialog.grab().save(str(output / (mode + "-" + ros_review_theme + "-expanded.png")))
    dialog.close()
    qtbot.waitUntil(lambda: dialog.cleanup_complete)




def test_frame_preview_can_shrink_after_large_frame_presentation(qtbot):
    """The displayed raster must not freeze a previously larger layout minimum."""
    from PySide6.QtWidgets import QVBoxLayout, QPushButton
    from ros_integration.ui.preview import FramePreview
    host = QWidget()
    layout = QVBoxLayout(host)
    preview = FramePreview(host)
    button = QPushButton("Continue", host)
    layout.addWidget(preview, 1)
    layout.addWidget(button)
    host.resize(700, 540)
    qtbot.addWidget(host)
    host.show()
    QApplication.processEvents()
    preview.set_frame(Frame(np.zeros((941, 1672, 3), np.uint8), {}, {}))
    QApplication.processEvents()
    host.resize(400, 260)
    QApplication.processEvents()
    assert host.height() == 260
    assert host.rect().contains(button.geometry())


