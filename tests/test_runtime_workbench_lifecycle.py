"""Qt close admission, retained worker completion and stale callback guards."""
from __future__ import annotations

import threading
import time
from dataclasses import replace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QTimer, Slot
from PySide6.QtWidgets import QWidget
from shiboken6 import delete, isValid

from runtime.workbench import (
    RuntimeCatalogContext, RuntimeTargetCatalog, RunInspectionController, WorkbenchLifecycle,
)
from runtime.workbench.ui import RunInspectionWindow
from runtime.workbench.ui.close_owner import WorkbenchControllerCloseOwner, _RETAINED_CLOSE_OWNERS
from ui_common import application_shutdown, notifications
from test_runtime_workbench_foundation import _Provider, _source_spec


@pytest.fixture
def shutdown_barrier(qt_application, monkeypatch):
    old = getattr(qt_application, "_application_shutdown_barrier", None)
    if old is not None and isValid(old):
        qt_application.removeEventFilter(old)
    exits = []
    barrier = application_shutdown.ApplicationShutdownBarrier(
        qt_application, exit_callback=lambda: exits.append(True))
    monkeypatch.setattr(qt_application, "_application_shutdown_barrier", barrier, raising=False)
    old_quit_policy = qt_application.quitOnLastWindowClosed()
    qt_application.setQuitOnLastWindowClosed(False)
    yield barrier, exits
    if isValid(barrier):
        qt_application.removeEventFilter(barrier)
        barrier._timer.stop()
        delete(barrier)
    if old is not None and isValid(old):
        qt_application.installEventFilter(old)
    qt_application.setQuitOnLastWindowClosed(old_quit_policy)


class CloseGate:
    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()
        self.failure = False
        self.failure_after_wait = False
        self.calls = 0
        self.threads = []

    def install(self, handle):
        original = handle._close_callback
        def close():
            self.calls += 1
            self.threads.append(threading.get_ident())
            self.entered.set()
            if self.failure:
                raise RuntimeError("exact owner release failed")
            assert self.release.wait(3.0), "test did not release the synthetic close"
            if self.failure_after_wait:
                raise RuntimeError("exact owner release failed")
            original()
        handle._close_callback = close


def create_window(qtbot, *, window_type=RunInspectionWindow, register=True, source_resolver=None):
    class Provider(_Provider):
        def descriptors(self, context):
            return tuple(replace(descriptor, configuration_schema={
                "type": "object", "properties": {"subject_id": {"type": "string"}}})
                for descriptor in super().descriptors(context))
    controller = RunInspectionController(
        RuntimeTargetCatalog((Provider(),)),
        RuntimeCatalogContext(program_mode="general",
            target_configurations={"tests.target": {"subject_id": "ready"}}))
    controller.open_selected(configuration={"subject_id": "ready"})
    gate = CloseGate()
    gate.install(controller._attachment.handle)
    window = window_type(controller, source_resolver=source_resolver)
    if register:
        qtbot.addWidget(window)
    window.show()
    return window, controller, gate


def finish_window(window, gate, qtbot):
    gate.failure = False
    gate.release.set()
    owner = window._close_owner
    owner.request_close(full=True)
    qtbot.waitUntil(owner.is_stopped, timeout=4000)
    if isValid(window):
        window.close()


def test_async_close_keeps_gui_responsive_coalesces_workers_and_blocks_queued_routes(
    qt_application, qtbot, shutdown_barrier, monkeypatch,
):
    window, controller, gate = create_window(qtbot)
    old_state = controller.state
    calls = []
    try:
        began = time.monotonic()
        window.detach_button.click()
        assert time.monotonic() - began < 0.2
        assert gate.entered.wait(2.0)
        worker = window._close_owner._worker
        assert worker.is_alive() and gate.threads == [worker.ident]
        assert worker.ident != threading.get_ident()
        assert window.target_status.text() == window.tr("Завершение…")
        for button in (window.start_button, window.detach_button, window.attach_button, window.refresh_button):
            assert not button.isEnabled()
        monkeypatch.setattr(controller, "refresh_state", lambda: calls.append("refresh"))
        monkeypatch.setattr(controller, "refresh_catalog", lambda *_a: calls.append("catalog"))
        window._poll_model_completion()
        window._refresh()
        window._commit_visible_configuration()
        window._on_source_resolved(_source_spec())
        window._on_configuration_changed({"subject_id": "changed"})
        window._render_state(old_state)
        window._close_active_target()
        assert calls == [] and gate.calls == 1
        assert not window.start_button.isEnabled()
        ticks = []
        QTimer.singleShot(0, lambda: ticks.append(True))
        qtbot.waitUntil(lambda: bool(ticks))
        assert not window.close()  # Full close escalates after this same worker.
        assert window._close_owner._worker is worker
        gate.release.set()
        qtbot.waitUntil(lambda: window._close_owner.is_stopped() and not window.isVisible())
        assert controller.state.lifecycle is WorkbenchLifecycle.CLOSED
        assert not worker.is_alive() and gate.calls == 1
        qtbot.waitUntil(lambda: not isValid(window._closer))
        assert window._close_owner not in _RETAINED_CLOSE_OWNERS
    finally:
        finish_window(window, gate, qtbot)


def test_close_failure_keeps_exact_handle_and_visible_retry_controls(
    qt_application, qtbot, shutdown_barrier, monkeypatch,
):
    errors = []
    monkeypatch.setattr(notifications, "warning", lambda _w, title, message: errors.append((title, message)))
    window, controller, gate = create_window(qtbot)
    handle = controller._attachment.handle
    gate.failure = True
    try:
        window.detach_button.click()
        qtbot.waitUntil(lambda: bool(errors))
        assert window.isVisible()
        assert controller._attachment.handle is handle and handle._closed is False
        assert handle.control_client.current_session is not None
        assert window._close_owner.cleanup_complete is False
        assert window.detach_button.isEnabled() and not window.attach_button.isEnabled()
        assert "exact owner release failed" in errors[0][1]
        assert not window._close_owner.status.busy
        gate.failure = False
        gate.release.set()
        window.detach_button.click()
        qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.CATALOG_READY
                        and not window._close_owner.status.busy and window.attach_button.isEnabled())
        assert gate.calls == 2 and handle._closed is True
        assert window.isVisible() and window.attach_button.isEnabled()
        assert window._close_owner.cleanup_complete is False  # Window still owns its controller.
        window.close()
        qtbot.waitUntil(lambda: window._close_owner.is_stopped() and not window.isVisible())
    finally:
        finish_window(window, gate, qtbot)


def test_failed_full_close_keeps_source_selector_reusable_after_owner_retry(
    qt_application, qtbot, shutdown_barrier, monkeypatch,
):
    errors = []
    monkeypatch.setattr(notifications, "warning", lambda *_args: errors.append(True))
    class Resolver:
        provider_id = "tests.reusable-resolver"
        def supported_file_extensions(self):
            return (".mp4",)
        def resolve_file(self, _path, **_kwargs):
            return _source_spec()
        def snapshot_current(self):
            return _source_spec()
    window, controller, gate = create_window(qtbot, source_resolver=Resolver())
    gate.failure = True
    try:
        assert not window.close()
        qtbot.waitUntil(lambda: bool(errors))
        assert window.isVisible() and not window.source_selector._shutting_down
        gate.failure = False
        gate.release.set()
        window.detach_button.click()
        qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.CATALOG_READY
                        and not window._close_owner.status.busy and window.attach_button.isEnabled())
        window.source_selector.resolve_path("synthetic.mp4")
        qtbot.waitUntil(lambda: controller.state.context.source == _source_spec())
        qtbot.waitUntil(lambda: "source-1" in window.source_selector.source_label.text())
        window.attach_button.click()
        qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.ATTACHED)
        assert window.isVisible() and not window.source_selector._shutting_down
    finally:
        finish_window(window, gate, qtbot)


def test_failed_partial_close_cancels_queued_full_escalation_before_partial_retry(
    qt_application, qtbot, shutdown_barrier, monkeypatch,
):
    errors = []
    monkeypatch.setattr(notifications, "warning", lambda *_args: errors.append(True))
    window, controller, gate = create_window(qtbot)
    gate.failure_after_wait = True
    try:
        window.detach_button.click()
        assert gate.entered.wait(2.0)
        assert not window.close()
        assert window._close_owner._full_requested
        gate.release.set()
        qtbot.waitUntil(lambda: bool(errors))
        assert window.isVisible() and controller.state.lifecycle is WorkbenchLifecycle.ERROR
        assert not window._close_owner._full_requested
        assert not window._full_close_requested and not window._close_after_cleanup
        assert window.detach_button.isEnabled()
        gate.failure_after_wait = False
        window.detach_button.click()
        qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.CATALOG_READY
                        and not window._close_owner.status.busy and window.attach_button.isEnabled())
        assert not window._close_owner.status.full_close
        assert window._close_owner.cleanup_complete is False
        assert window.isVisible() and window.attach_button.isEnabled()
        window.attach_button.click()
        qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.ATTACHED)
    finally:
        gate.failure_after_wait = False
        finish_window(window, gate, qtbot)


def test_local_pending_close_does_not_repost_global_quit_or_override_another_veto(
    qt_application, qtbot, shutdown_barrier,
):
    barrier, exits = shutdown_barrier
    stopped = []
    resource = object()
    proof = [False]
    barrier.retain(resource, request_stop=lambda: stopped.append(True), is_stopped=lambda: proof[0])
    class Veto(QWidget):
        allow_close = False
        def closeEvent(self, event):
            if not self.allow_close and window.isVisible():
                window.close()
            event.setAccepted(self.allow_close)
    veto = Veto()
    qtbot.addWidget(veto)
    veto.show()
    window, controller, gate = create_window(qtbot)
    try:
        QCoreApplication.sendEvent(qt_application, QEvent(QEvent.Type.Quit))
        assert gate.entered.wait(2.0)
        assert not barrier.quitting and not stopped and not exits
        gate.release.set()
        qtbot.waitUntil(lambda: window._close_owner.is_stopped() and not window.isVisible())
        assert veto.isVisible() and not barrier.quitting and not stopped and not exits
        veto.allow_close = True
        veto.close()
        QCoreApplication.sendEvent(qt_application, QEvent(QEvent.Type.Quit))
        assert barrier.quitting and stopped == [True]
        assert not exits
        proof[0] = True
        qtbot.waitUntil(lambda: exits == [True])
        assert gate.calls == 1 and controller.state.lifecycle is WorkbenchLifecycle.CLOSED
    finally:
        proof[0] = True
        veto.allow_close = True
        veto.close()
        finish_window(window, gate, qtbot)
        barrier.forget(resource)


def test_deleted_coordinator_and_window_leave_pure_owner_until_accepted_shutdown_proof(
    qt_application, qtbot, shutdown_barrier,
):
    barrier, exits = shutdown_barrier
    window, controller, gate = create_window(qtbot, register=False)
    owner = window._close_owner
    try:
        window.detach_button.click()
        assert gate.entered.wait(2.0)
        delete(window._closer)
        delete(window)
        assert owner in barrier._resources and owner in _RETAINED_CLOSE_OWNERS
        QCoreApplication.sendEvent(qt_application, QEvent(QEvent.Type.Quit))
        assert barrier.quitting and not exits and owner.cleanup_complete is False
        gate.release.set()
        qtbot.waitUntil(lambda: exits == [True])
        assert owner.cleanup_complete is True and owner._worker is None
        assert owner not in barrier._resources and owner not in _RETAINED_CLOSE_OWNERS
        assert controller.state.lifecycle is WorkbenchLifecycle.CLOSED
        assert gate.calls == 1
    finally:
        gate.release.set()
        owner.request_close(full=True)
        qtbot.waitUntil(owner.is_stopped, timeout=4000)


def test_deleted_barrier_before_window_uses_pure_stop_without_deleted_qobject_calls(
    qt_application, qtbot, shutdown_barrier,
):
    barrier, _exits = shutdown_barrier
    window, controller, gate = create_window(qtbot, register=False)
    owner = window._close_owner
    try:
        delete(barrier)
        delete(window)
        assert gate.entered.wait(2.0)
        assert owner in _RETAINED_CLOSE_OWNERS and owner.cleanup_complete is False
        gate.release.set()
        qtbot.waitUntil(owner.is_stopped)
        assert controller.state.lifecycle is WorkbenchLifecycle.CLOSED
        qtbot.waitUntil(lambda: not isValid(window._closer))
    finally:
        gate.release.set()
        owner.request_close(full=True)
        qtbot.waitUntil(owner.is_stopped, timeout=4000)


def test_queued_old_state_cannot_revert_reopened_session_and_delivery_stays_on_gui(
    qt_application, qtbot, shutdown_barrier,
):
    class Window(RunInspectionWindow):
        render_threads = []
        @Slot(object)
        def _render_state(self, state):
            self.render_threads.append(threading.get_ident())
            super()._render_state(state)
    window, controller, gate = create_window(qtbot, window_type=Window)
    try:
        controller.submit_action("start")
        old = controller.state
        gate.release.set()
        window.detach_button.click()
        qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.CATALOG_READY
                        and window.attach_button.isEnabled())
        window.attach_button.click()
        qtbot.waitUntil(lambda: controller.state.lifecycle is WorkbenchLifecycle.ATTACHED)
        window._bridge.state_changed.emit(old)
        qt_application.processEvents()
        values = {window.state_tree.topLevelItem(i).text(0): window.state_tree.topLevelItem(i).text(1)
                  for i in range(window.state_tree.topLevelItemCount())}
        assert values["state"] == '"idle"'
        assert set(window.render_threads) == {threading.get_ident()}
        assert window.detach_button.isEnabled() and not window.attach_button.isEnabled()
    finally:
        finish_window(window, gate, qtbot)


def test_close_thread_creation_failure_is_explicit_and_retry_does_not_lose_owner(monkeypatch):
    class Controller:
        calls = 0
        def close(self):
            self.calls += 1
    controller = Controller()
    owner = WorkbenchControllerCloseOwner(controller)
    original = threading.Thread
    def fail(*args, **kwargs):
        del args, kwargs
        raise RuntimeError("close worker construction failed")
    try:
        with monkeypatch.context() as patch:
            patch.setattr(threading, "Thread", fail)
            owner.request_close(full=True)
            assert not owner.status.busy and owner.cleanup_complete is False
            assert "close worker construction failed" in str(owner.status.error)
            assert owner in _RETAINED_CLOSE_OWNERS and controller.calls == 0
        assert threading.Thread is original
        owner.request_close(full=True)
        deadline = time.monotonic() + 2.0
        while not owner.is_stopped() and time.monotonic() < deadline:
            time.sleep(0.003)
        assert owner.cleanup_complete is True and controller.calls == 1
        assert owner not in _RETAINED_CLOSE_OWNERS
    finally:
        owner.request_close(full=True)
