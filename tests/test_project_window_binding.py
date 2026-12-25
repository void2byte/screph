"""Real session/startup UI with fake native I/O; no user's windows are read."""
from dataclasses import replace
import json
import threading

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog

from automation_runtime.manager_gui.gui_automation import projects
from automation_runtime.manager_gui.gui_automation import window_binding as module
from screph_capture.window_capture_session import WindowCaptureSession
from screph_capture.contracts import CaptureTargetUnavailableError, FramePacket, PhysicalRect
from screph_capture.window_contracts import WindowFrame, WindowInfo
from screph_capture.window_target import WindowReference
from screen_selector.capture.ui.window_binding_dialog import WindowBindingDialog


class Provider:
    error_codes = frozenset({"fixture_stale"})
    authority = "a" * 32

    def __init__(self):
        self.window = WindowInfo(WindowReference("x11", self.authority, "b" * 32, 12),
                                 100, "Fixture", "Fixture", True, False,
                                 PhysicalRect(20, 30, 100, 50), 1)
        self.close_complete = True
        self.resolve_count = 0
        self.closed = 0
        self.suspended = 0
        self.suspend_entered = threading.Event()
        self.suspend_continue = threading.Event()
        self.suspend_continue.set()

    def open(self, **_options):
        pass

    def enumerate_windows(self, exclude_process_id=None, **_options):
        return [self.window]

    def resolve(self, reference, **_options):
        self.resolve_count += 1
        if reference != self.window.reference:
            error = CaptureTargetUnavailableError("old claim")
            error.code = "fixture_stale"
            raise error
        return self.window

    def capture(self, reference, **_options):
        window = self.resolve(reference)
        rect = window.rect
        return WindowFrame(window, FramePacket(
            1, 100, rect.width, rect.height, rect.width * 4,
            b"\x00\x00\x00\xff" * rect.width * rect.height, "window", reference.source_id,
        ))

    def close(self, **_options):
        self.closed += 1
        return self.close_complete

    def suspend_capture(self, **_options):
        self.suspend_entered.set()
        assert self.suspend_continue.wait(2)
        self.suspended += 1


@pytest.fixture
def binding_fixture():
    provider = Provider()
    session = WindowCaptureSession(provider_factory=lambda: provider)
    binding = module.ProjectWindowBinding(provider.window.hint, session=session)
    yield provider, binding
    provider.close_complete = True
    if not binding.close(timeout=1):
        assert binding.retry_cleanup(timeout=1)


def bind(provider, binding):
    binding._wait(binding.session.open())
    window = binding._wait(binding.session.select(provider.window.reference))
    binding.accept_selection(window)


def payload(provider):
    return {
        "coordinate_contract": {"space": "screenshot_raw_px", "units": "px", "origin": "top_left"},
        "capture_context": {
            "raw_size_px": {"w": 100, "h": 50},
            "capture_target": {"kind": "window", "coordinate_space": "screen_physical_px",
                               "window_hint": provider.window.hint.to_dict()},
        },
        "gui_elements": [{"id": "button", "display_id": "1", "image_series": [],
                          "bounding_box": {"x1": 10, "y1": 5, "width": 20, "height": 10}}],
    }


def test_each_element_coordinate_read_resolves_current_claim(binding_fixture, tmp_path):
    provider, binding = binding_fixture
    bind(provider, binding)
    path = tmp_path / "project.json"
    path.write_text(json.dumps(payload(provider)), encoding="utf-8")
    element = projects.load_project_elements(path, window_binding=binding)[0]
    assert element.area == (30, 35, 20, 10)
    provider.window = replace(provider.window, rect=PhysicalRect(-400, 60, 200, 100), geometry_revision=2)
    assert element.area == (-380, 70, 40, 20)
    assert element.center == (-360, 80)
    assert element.bounding_box == {"x1": -380, "y1": 70, "width": 40, "height": 20}
    assert element.source_bounding_box == {"x1": 10, "y1": 5, "width": 20, "height": 10}

    # Same ID, PID, class and title do not authorize reuse of a retired claim.
    provider.window = replace(provider.window, reference=replace(provider.window.reference, token="c" * 32))
    with pytest.raises(projects.ProjectCoordinateError, match="выберите окно заново"):
        _ = element.area


def test_saved_hint_does_not_start_native_io_or_bind_itself(binding_fixture, tmp_path):
    provider, binding = binding_fixture
    path = tmp_path / "project.json"
    path.write_text(json.dumps(payload(provider)), encoding="utf-8")
    assert projects.validate_project(path) == (True, [])
    with pytest.raises(projects.ProjectCoordinateError, match="явный выбор"):
        projects.load_project_elements(path)
    assert binding.session.snapshot()["state"] == "new"
    assert provider.resolve_count == 0


def test_window_source_cannot_bypass_binding_with_saved_global_coordinates(binding_fixture, tmp_path):
    provider, _binding = binding_fixture
    data = payload(provider)
    data["coordinate_contract"]["space"] = "screen_physical_px"
    path = tmp_path / "project.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert projects.validate_project(path)[0] is False
    with pytest.raises(projects.ProjectCoordinateError, match="screenshot_raw_px"):
        projects.load_project_elements(path)


def test_startup_picker_requires_explicit_choice_and_keeps_program_owner(binding_fixture, qtbot):
    provider, binding = binding_fixture
    dialog = WindowBindingDialog(binding.session, hint=provider.window.hint)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.windows.count() == 1)
    assert dialog.windows.currentIndex() == -1
    assert not dialog.confirm.isEnabled()
    assert binding.session.snapshot()["selected_reference"] is None
    dialog.windows.setCurrentIndex(0)
    qtbot.mouseClick(dialog.confirm, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.result() == QDialog.DialogCode.Accepted)
    binding.accept_selection(dialog.selected_window)
    dialog.deleteLater()
    qtbot.wait(20)
    assert binding.current_window() == provider.window
    assert provider.closed == 0
    assert provider.suspended == 1


def test_picker_waits_for_pipeline_release_before_accepting(binding_fixture, qtbot):
    provider, binding = binding_fixture
    provider.suspend_continue.clear()
    dialog = WindowBindingDialog(binding.session, hint=provider.window.hint)
    qtbot.addWidget(dialog)
    dialog.show()
    try:
        qtbot.waitUntil(lambda: dialog.windows.count() == 1)
        dialog.windows.setCurrentIndex(0)
        qtbot.mouseClick(dialog.confirm, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(provider.suspend_entered.is_set)
        assert dialog.selected_window is None
        assert dialog.result() != QDialog.DialogCode.Accepted
        assert not dialog.confirm.isEnabled()
    finally:
        provider.suspend_continue.set()
    qtbot.waitUntil(lambda: dialog.result() == QDialog.DialogCode.Accepted)
    assert dialog.selected_window == provider.window
    assert binding.session.snapshot()["selected_reference"] == provider.window.reference


def test_picker_cancel_never_confirms_a_hint(binding_fixture, qtbot):
    provider, binding = binding_fixture
    dialog = WindowBindingDialog(binding.session, hint=provider.window.hint)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.windows.count() == 1)
    dialog.reject()
    assert dialog.selected_window is None
    assert binding.session.snapshot()["selected_reference"] is None
    with pytest.raises(module.ProjectWindowBindingError, match="Нет действующей"):
        binding.current_window()


def test_cleanup_failure_retains_owner_and_blocks_replacement_until_explicit_retry(binding_fixture):
    provider, binding = binding_fixture
    bind(provider, binding)
    provider.close_complete = False
    assert binding.close(timeout=1) is False
    assert binding in module._RETAINED
    with pytest.raises(module.ProjectWindowCleanupError):
        module.ProjectWindowBinding(provider.window.hint, session=WindowCaptureSession(provider_factory=lambda: provider))
    provider.close_complete = True
    assert binding.retry_cleanup(timeout=1) is True
    assert binding not in module._RETAINED
    assert provider.closed == 2


def test_nonwindow_startup_does_not_construct_a_window_session(tmp_path, monkeypatch):
    data = payload(Provider())
    data["capture_context"]["capture_target"] = {
        "kind": "region", "coordinate_space": "screen_physical_px",
        "rect": {"x": 0, "y": 0, "w": 100, "h": 50},
    }
    path = tmp_path / "region.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(module, "ProjectWindowBinding", lambda *_a, **_k: pytest.fail("unneeded native binding"))
    with module.open_project_window_binding(path) as binding:
        assert binding is None
        assert projects.load_project_elements(path, window_binding=binding)[0].area == (10, 5, 20, 10)


def test_first_startup_picker_rejects_worker_before_constructing_qapplication(monkeypatch):
    from PySide6 import QtCore, QtWidgets

    errors = []
    constructed = []

    class UnexpectedApplication:
        def __init__(self, _arguments):
            constructed.append(True)
            raise AssertionError("QApplication must not be created on a worker")

    def start():
        try:
            module._select_window_interactively(None)
        except Exception as exc:
            errors.append(exc)

    # Restore the Qt module before pytest-qt processes events after the call.
    with monkeypatch.context() as patch:
        patch.setattr(QtCore.QCoreApplication, "instance", staticmethod(lambda: None))
        patch.setattr(QtWidgets, "QApplication", UnexpectedApplication)
        worker = threading.Thread(target=start)
        worker.start()
        worker.join(timeout=2)
    assert not worker.is_alive()
    assert not constructed
    assert len(errors) == 1
    assert isinstance(errors[0], module.ProjectWindowBindingError)
    assert "главный поток" in str(errors[0])


def test_startup_binding_rejects_a_project_changed_during_selection(tmp_path, monkeypatch):
    from screph_capture import window_provider_factory

    provider = Provider()
    session = WindowCaptureSession(provider_factory=lambda: provider)
    path = tmp_path / "window.json"
    data = payload(provider)
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(window_provider_factory, "create_window_capture_session", lambda: session)

    def choose(binding):
        binding._wait(session.open())
        return binding._wait(session.select(provider.window.reference))

    monkeypatch.setattr(module, "_select_window_interactively", choose)
    with module.open_project_window_binding(path) as binding:
        data["gui_elements"][0]["description_human"] = "changed"
        path.write_text(json.dumps(data), encoding="utf-8")
        calls = provider.resolve_count
        with pytest.raises(projects.ProjectCoordinateError, match="Проект изменился"):
            projects.load_project_elements(path, window_binding=binding)
        assert provider.resolve_count == calls
    assert provider.closed == 1


@pytest.mark.parametrize("action_fails", [False, True])
def test_generated_program_owns_public_startup_binding_until_action_finishes(
    tmp_path, monkeypatch, qtbot, action_fails
):
    import runpy
    from types import SimpleNamespace

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    import automation_runtime
    from screph_capture import window_provider_factory
    from screen_selector.selector.application import project_script_service
    from screen_selector.selector.domain.models import ScreenElement

    provider = Provider()
    session = WindowCaptureSession(provider_factory=lambda: provider)
    monkeypatch.setattr(window_provider_factory, "create_window_capture_session", lambda: session)
    data = payload(provider)
    data["project_info"] = {"project_id": "window-program-fixture"}
    (tmp_path / "window.json").write_text(json.dumps(data), encoding="utf-8")
    element = ScreenElement(10, 5, 30, 15, id="button", name="Button")
    handler = SimpleNamespace(main_window_ref=SimpleNamespace(
        selection_manager=SimpleNamespace(get_all_elements_flat=lambda: [element]),
    ))
    generated = project_script_service.generate_project_main_py(
        handler, str(tmp_path), "window", "en_US"
    )
    actions = []

    def record_action(area):
        assert provider.closed == 0
        assert provider.suspended == 1
        assert session.snapshot()["selected_reference"] == provider.window.reference
        actions.append(area)
        if action_fails:
            raise RuntimeError("fixture action failed")

    monkeypatch.setattr(automation_runtime, "click_in_area", record_action)
    program = runpy.run_path(generated, run_name="window_program_fixture")
    program["run_automation"].__globals__["time"] = SimpleNamespace(sleep=lambda _seconds: None)
    confirmed = []
    choose = QTimer()

    def confirm_window():
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, WindowBindingDialog) and dialog.windows.count():
            choose.stop()
            assert dialog.windows.currentIndex() == -1
            assert session.snapshot()["selected_reference"] is None
            dialog.windows.setCurrentIndex(0)
            dialog.confirm.click()
            confirmed.append(True)

    choose.timeout.connect(confirm_window)
    choose.start(5)
    deadline = QTimer()
    deadline.setSingleShot(True)
    deadline.timeout.connect(lambda: QApplication.activeModalWidget().reject()
                             if QApplication.activeModalWidget() is not None else None)
    deadline.start(3000)
    try:
        if action_fails:
            with pytest.raises(RuntimeError, match="fixture action failed"):
                program["run_automation"]()
        else:
            program["run_automation"]()
    finally:
        choose.stop()
        deadline.stop()
    assert confirmed == [True]
    assert actions == [(30, 35, 20, 10)]
    assert provider.closed == 1
    assert session.snapshot()["cleanup_complete"] is True
    assert session.snapshot()["thread_alive"] is False
