from ui_common import notifications

from types import SimpleNamespace
from pathlib import Path

from gui import app as app_module
from gui.update_flow import (
    UpdateDiscoveryError,
    UpdateFlowStatus,
)
from PySide6.QtWidgets import QMessageBox


class _Jobs:
    def __init__(self):
        self.execute = None

    def start(self, _name, execute, **_kwargs):
        self.execute = execute


class _FlowHarness:
    def _show_update_launch_progress(self):
        pass

    def _close_update_launch_progress(self):
        pass

    def __init__(self):
        self._update_launch_jobs = _Jobs()

    def _complete_update_manager_launch(self, *args):
        return app_module.Application._complete_update_manager_launch(self, *args)

    def complete_launch(self):
        value = self._update_launch_jobs.execute(None, SimpleNamespace(checkpoint=lambda: None))
        app_module.Application._on_update_manager_launch_finished(
            self, SimpleNamespace(status=app_module.JobStatus.SUCCEEDED, value=value)
        )

    _update_shutdown_in_progress = False
    tray_app = None
    app = SimpleNamespace(quit=lambda: None)

    def _get_update_dialog_parent(self):
        return None

    def _confirm_update_installation(self, _latest_version):
        return True

    def _get_selector_main_window(self):
        return None

    def _ensure_selector_project_ready_for_update(self, _selector_window):
        return True

    def _stop_selector_recording_for_update(self, _selector_window):
        return True

    def _save_application_settings_for_update(self):
        return True

    def _begin_codegen_shutdown_for_update(self, _on_complete):
        return None

    def _close_windows_for_update(self, _selector_window):
        return True

    def _make_guarded_callback(self, _name, callback):
        return callback

    def _finish_update_installation_flow(self, selector_window):
        return app_module.Application._finish_update_installation_flow(
            self,
            selector_window,
        )

    def _continue_update_after_codegen(self, selector_window, succeeded):
        return app_module.Application._continue_update_after_codegen(
            self,
            selector_window,
            succeeded,
        )

    def _poll_codegen_shutdown_for_update(self, **kwargs):
        return app_module.Application._poll_codegen_shutdown_for_update(
            self,
            **kwargs,
        )

    def _record_handled_exception(self, *_args, **_kwargs):
        return None


def _start_flow(harness, **kwargs):
    return app_module.Application.start_update_installation_flow(
        harness,
        **kwargs,
    )


def test_update_flow_keeps_windows_until_verified_launch(monkeypatch):
    harness = _FlowHarness()
    monkeypatch.setattr(
        app_module,
        "launch_update_manager",
        lambda **_kwargs: (True, "scheduled"),
    )
    monkeypatch.setattr(app_module.QTimer, "singleShot", lambda *_args: None)

    closed = []
    harness._close_windows_for_update = lambda _selector: closed.append(True) or True
    result = _start_flow(harness, confirm=False)

    assert result.status is UpdateFlowStatus.PREPARING
    assert result.started is False
    assert harness._update_shutdown_in_progress is True
    assert closed == []
    harness.complete_launch()
    assert closed == [True]


def test_update_flow_fails_closed_when_discovery_fails(monkeypatch):
    class DiscoveryFailureHarness(_FlowHarness):
        def _get_selector_main_window(self):
            raise UpdateDiscoveryError("selector state unavailable")

    warnings = []
    monkeypatch.setattr(
        notifications,
        "warning",
        lambda *args: warnings.append(args),
    )
    monkeypatch.setattr(
        app_module,
        "launch_update_manager",
        lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("updater must not be scheduled")
        ),
    )

    result = _start_flow(DiscoveryFailureHarness(), confirm=False)

    assert result.status is UpdateFlowStatus.DISCOVERY_FAILED
    assert result.started is False
    assert warnings


def test_update_flow_distinguishes_cancelled_and_blocked():
    cancelled = _FlowHarness()
    cancelled._confirm_update_installation = lambda _latest_version: False
    cancelled_result = _start_flow(cancelled, confirm=True)

    blocked = _FlowHarness()
    blocked._update_shutdown_in_progress = True
    blocked_result = _start_flow(blocked, confirm=False)

    assert cancelled_result.status is UpdateFlowStatus.CANCELLED
    assert blocked_result.status is UpdateFlowStatus.BLOCKED


def test_update_flow_returns_preparing_while_codegen_shutdown_is_pending(
    monkeypatch,
):
    harness = _FlowHarness()
    callbacks = []
    harness._begin_codegen_shutdown_for_update = lambda callback: (
        callbacks.append(callback)
        or app_module.UpdateFlowResult(
            UpdateFlowStatus.PREPARING,
            "waiting for Codegen",
        )
    )
    close_calls = []
    harness._close_windows_for_update = lambda _selector: close_calls.append(1) or True
    monkeypatch.setattr(
        app_module,
        "launch_update_manager",
        lambda **_kwargs: (True, "scheduled"),
    )
    monkeypatch.setattr(app_module.QTimer, "singleShot", lambda *_args: None)

    result = _start_flow(harness, confirm=False)

    assert result.status is UpdateFlowStatus.PREPARING
    assert harness._update_shutdown_in_progress is True
    assert close_calls == []

    callbacks[0](True)
    assert close_calls == []
    harness.complete_launch()
    assert close_calls == [1]


def test_startup_update_prompt_is_non_blocking_until_user_chooses(monkeypatch):
    dialog_calls = []
    installation_calls = []
    tray_calls = []
    controller = SimpleNamespace(
        tray_app=SimpleNamespace(
            show_notification=lambda *args, **kwargs: tray_calls.append((args, kwargs))
        ),
        main_window=object(),
        start_update_installation_flow=lambda **kwargs: installation_calls.append(
            kwargs
        ),
    )
    result = SimpleNamespace(
        current_version="1.0.0",
        latest_version="1.1.0",
        package_title="Screph",
        available_updates=(),
    )

    monkeypatch.setattr(
        app_module,
        "show_non_blocking_message_box",
        lambda _parent, **kwargs: dialog_calls.append(kwargs) or object(),
    )

    app_module.Application._notify_update_available(controller, result)

    assert tray_calls
    assert tray_calls[0][1] == {"category": "updates", "route": "quick.components"}
    assert len(dialog_calls) == 1
    assert installation_calls == []

    dialog_calls[0]["on_button"](QMessageBox.StandardButton.Yes)

    assert installation_calls == [
        {"latest_version": "1.1.0", "confirm": False}
    ]


def test_codegen_shutdown_poll_uses_qtimer_state_machine(monkeypatch):
    harness = _FlowHarness()
    scheduled = []
    completed = []
    instance = SimpleNamespace(pid=123)
    states = iter(([instance], []))
    harness._list_codegen_instances = lambda: next(states)
    monkeypatch.setattr(app_module.time, "monotonic", lambda: 1.0)
    monkeypatch.setattr(
        app_module.QTimer,
        "singleShot",
        lambda delay, callback: scheduled.append((delay, callback)),
    )

    app_module.Application._poll_codegen_shutdown_for_update(
        harness,
        stage="graceful",
        deadline_monotonic=5.0,
        on_complete=completed.append,
    )

    assert completed == []
    assert scheduled[0][0] == 100
    scheduled[0][1]()
    assert completed == [True]

    source = Path("gui/app.py").read_text(encoding="utf-8")
    assert "_wait_for_codegen_shutdown" not in source
    assert "time.sleep(" not in source


def test_codegen_forced_shutdown_preserves_full_reference_and_requires_a_receipt(monkeypatch):
    harness = _FlowHarness()
    completed = []
    calls = []
    instance = SimpleNamespace(pid=123, instance_id="a" * 32, process_create_time=1000.0, session_id="s")
    harness._list_codegen_instances = lambda: [instance]
    monkeypatch.setattr(app_module.time, "monotonic", lambda: 10.0)
    monkeypatch.setattr(app_module.QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(notifications, "warning", lambda *args: None)
    monkeypatch.setattr(app_module, "terminate_codegen_instances", lambda refs: calls.append(refs) or [])
    app_module.Application._poll_codegen_shutdown_for_update(
        harness, stage="graceful", deadline_monotonic=5.0, on_complete=completed.append,
    )
    assert calls == [[instance]]
    assert completed == [False]


def test_failed_updater_launch_keeps_application_open(monkeypatch):
    harness = _FlowHarness()
    closed = []
    quits = []
    warnings = []
    harness._close_windows_for_update = lambda _selector: closed.append(True) or True
    monkeypatch.setattr(app_module, "launch_update_manager", lambda **kwargs: (False, "startup failed"))
    monkeypatch.setattr(app_module.notifications, "warning", lambda *args: warnings.append(args))
    monkeypatch.setattr(app_module.QTimer, "singleShot", lambda *args: quits.append(args))
    assert _start_flow(harness, confirm=False).status is UpdateFlowStatus.PREPARING
    harness.complete_launch()
    assert not closed
    assert not quits
    assert warnings
    assert not harness._update_shutdown_in_progress


def test_updater_launch_runs_off_gui_thread_and_keeps_event_loop_responsive(qtbot, monkeypatch):
    import threading
    from PySide6.QtCore import QObject, QTimer
    from runtime.qt_jobs import QtJobController

    class Controller(QObject, _FlowHarness):
        def __init__(self):
            QObject.__init__(self)
            _FlowHarness.__init__(self)
            self._update_launch_jobs = QtJobController(self)
            self._update_launch_jobs.finished.connect(self.receive)
            self.completed = False

        def receive(self, result):
            app_module.Application._on_update_manager_launch_finished(self, result)
            self.completed = True

    controller = Controller()
    release = threading.Event()
    entered = threading.Event()
    worker_threads = []
    closed = []
    heartbeats = []
    controller._close_windows_for_update = lambda _selector: closed.append(True) or True
    def launch(**kwargs):
        worker_threads.append(threading.get_ident())
        entered.set()
        assert release.wait(3)
        kwargs["checkpoint"]()
        return False, "test launch failure"
    monkeypatch.setattr(app_module, "launch_update_manager", launch)
    monkeypatch.setattr(app_module.notifications, "warning", lambda *args: None)
    try:
        assert _start_flow(controller, confirm=False).status is UpdateFlowStatus.PREPARING
        QTimer.singleShot(0, lambda: heartbeats.append(True))
        qtbot.waitUntil(lambda: entered.is_set() and bool(heartbeats))
        assert worker_threads != [threading.get_ident()]
        assert not closed
        release.set()
        qtbot.waitUntil(lambda: controller.completed)
        assert not closed
        assert not controller._update_shutdown_in_progress
    finally:
        release.set()
        controller._update_launch_jobs.shutdown()


def test_update_launch_progress_can_cancel_without_closing_application(qtbot, monkeypatch):
    import threading
    from PySide6.QtCore import QObject, Qt
    from PySide6.QtWidgets import QPushButton
    from runtime.qt_jobs import QtJobController

    class Controller(QObject, _FlowHarness):
        _show_update_launch_progress = app_module.Application._show_update_launch_progress
        _close_update_launch_progress = app_module.Application._close_update_launch_progress

        def __init__(self):
            QObject.__init__(self)
            _FlowHarness.__init__(self)
            self._update_launch_jobs = QtJobController(self)
            self._update_launch_jobs.finished.connect(self.receive)
            self.completed = False

        def receive(self, result):
            app_module.Application._on_update_manager_launch_finished(self, result)
            self.completed = True

    controller = Controller()
    entered = threading.Event()
    closed = []
    controller._close_windows_for_update = lambda _selector: closed.append(True) or True
    def launch(**kwargs):
        entered.set()
        while True:
            kwargs["checkpoint"]()
            threading.Event().wait(0.01)
    monkeypatch.setattr(app_module, "launch_update_manager", launch)
    try:
        assert _start_flow(controller, confirm=False).status is UpdateFlowStatus.PREPARING
        progress = controller._update_launch_progress
        qtbot.addWidget(progress)
        assert progress.windowModality() == Qt.WindowModality.ApplicationModal
        qtbot.waitUntil(entered.is_set)
        qtbot.mouseClick(progress.findChild(QPushButton), Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: controller.completed)
        assert not closed
        assert not controller._update_shutdown_in_progress
        assert controller._update_launch_progress is None
    finally:
        controller._update_launch_jobs.shutdown()
