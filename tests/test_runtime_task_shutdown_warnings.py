"""Meaningful domain work warns; raw native threads drain after owners close."""
from threading import Event
from time import monotonic
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QThread
from PySide6.QtWidgets import QLabel, QPushButton, QWidget
from shiboken6 import isValid

from ui_common.application_shutdown import application_shutdown_barrier


def test_thread_finished_cannot_release_or_delete_before_native_join(qapp, qtbot):
    from ui_common.shutdown_thread import ShutdownThread

    class NativeJoinGate(QThread):
        join_allowed = False

        def wait(self, timeout):
            assert timeout == 0
            return self.join_allowed

    thread = NativeJoinGate()
    stop_calls, done, deleted = [], [], []
    retained = ShutdownThread(thread, request_stop=lambda: stop_calls.append(True))
    retained.finished.connect(lambda: done.append(retained.native_joined))
    thread.destroyed.connect(lambda *_: deleted.append(retained.native_joined))
    barrier = application_shutdown_barrier()
    try:
        thread.finished.emit()
        assert isValid(thread)
        assert retained in barrier._resources
        assert not retained.cleanup_complete()
        assert not barrier.forget(retained)
        assert not done and not deleted and not stop_calls
        # A queued finished callback after a successful poll cannot emit twice.
        thread.join_allowed = True
        retained._poll()
        retained._thread_finished()
        assert done == [True]
        assert retained not in barrier._resources
        qtbot.waitUntil(lambda: not isValid(thread))
        assert deleted == [True]
    finally:
        if isValid(retained):
            thread.join_allowed = True
            retained._poll()


def test_runtime_dependency_probe_is_silent_but_installation_warns(qapp):
    from gui.runtime_dependencies_tab import RuntimeDependenciesTab

    owner = SimpleNamespace(tr=lambda text: text, _status_job=SimpleNamespace(is_running=True),
                            _install_job=SimpleNamespace(is_running=False),
                            _ml_pack_download_thread=None, _ml_pack_publication_thread=None)
    assert RuntimeDependenciesTab.active_task_descriptions(owner) == []
    owner._install_job.is_running = True
    assert len(RuntimeDependenciesTab.active_task_descriptions(owner)) == 1


def test_capture_paused_recording_and_pending_export_are_significant(qapp):
    from screen_selector.capture.widget import ScreenCaptureWidget

    controller = SimpleNamespace(
        recording_controller=SimpleNamespace(recording_state='paused'),
        action_sequence_controller=SimpleNamespace(recording_state='idle'),
        source_controller=SimpleNamespace(recording_state='idle'),
        export_controller=SimpleNamespace(is_exporting=True),
        action_cv_consumer_controller=SimpleNamespace(is_running=False),
        _video_cut_jobs=SimpleNamespace(is_running=False))
    owner = SimpleNamespace(controller=controller, tr=lambda text: text)
    descriptions = ScreenCaptureWidget.active_task_descriptions(owner)
    assert len(descriptions) == 2
    controller.recording_controller.recording_state = 'idle'
    controller.export_controller.is_exporting = False
    assert ScreenCaptureWidget.active_task_descriptions(owner) == []


def test_cv_live_preview_is_silent_but_committed_pending_work_warns(qapp, qtbot):
    from screen_selector.cv.async_ops.integration import CVApplyJobCoordinator

    panel = QWidget()
    qtbot.addWidget(panel)
    owner = CVApplyJobCoordinator(panel)
    owner._jobs = SimpleNamespace(is_running=True)
    owner._active_request = SimpleNamespace(live_preview=True)
    assert owner.active_task_descriptions() == []
    owner._pending = (SimpleNamespace(live_preview=False), lambda *_: None)
    assert owner.active_task_descriptions()
    assert owner.active_task_descriptions()[0] in application_shutdown_barrier().active_task_descriptions(panel)
    owner._pending = None
    owner._active_request.live_preview = False
    assert owner.active_task_descriptions()
    owner._jobs.is_running = False
    assert owner.active_task_descriptions() == []


def test_pack_transfer_survives_owner_destruction_and_waits_nonblocking(qapp, qtbot):
    from gui.runtime_dependencies_tab import RuntimeDependenciesTab

    release = Event()
    entered = Event()
    cancelled = Event()

    class TransferThread(QThread):
        def run(self):
            entered.set()
            release.wait(3)

    class TransferWorker(QObject):
        def cancel(self):
            cancelled.set()

    owner = QWidget()
    owner._runtime_status_closed = False
    thread, worker = TransferThread(), TransferWorker()
    barrier = application_shutdown_barrier()
    resource = RuntimeDependenciesTab._retain_pack_transfer(owner, thread, worker)
    thread.start()
    try:
        qtbot.waitUntil(entered.is_set)
        before = monotonic()
        owner.deleteLater()
        qtbot.waitUntil(lambda: not isValid(owner))
        assert monotonic() - before < 1
        assert cancelled.is_set()
        assert resource in barrier._resources
        assert thread.isRunning()
        release.set()
        qtbot.waitUntil(lambda: resource not in barrier._resources)
        assert resource.native_joined
    finally:
        release.set()
        if isValid(thread):
            thread.wait(3000)
        barrier.forget(resource)
        if isValid(owner):
            owner.deleteLater()
        if isValid(worker):
            worker.deleteLater()
        if isValid(thread):
            thread.deleteLater()


@pytest.mark.parametrize('destroy_owner', [False, True])
def test_action_cv_cleanup_does_not_terminate_or_publish_late_result(qapp, qtbot, monkeypatch, destroy_owner):
    import screen_selector.capture.application.action_cv_consumer_controller as module
    from screen_selector.cv.action_consumer import ActionCvConsumerRunConfig

    entered, release = Event(), Event()

    def run_session(*args, **kwargs):
        entered.set()
        release.wait(3)
        return SimpleNamespace(stats={}, to_dict=lambda: {'late': True})

    monkeypatch.setattr(module, 'run_action_cv_consumer_session', run_session)
    parent = QWidget()
    controller = module.ActionCvConsumerController(parent)
    results = []
    controller.finished.connect(results.append)
    assert controller.start('fixture', config=ActionCvConsumerRunConfig())
    operation_id = controller._active_operation_id
    worker = controller._worker
    resource = controller._retained_worker
    barrier = application_shutdown_barrier()
    try:
        qtbot.waitUntil(entered.is_set)
        before = monotonic()
        if destroy_owner:
            parent.deleteLater()
            qtbot.waitUntil(lambda: not isValid(parent))
        else:
            controller.cleanup()
            assert controller.operation_status(operation_id)['state'] == 'cancelling'
        assert monotonic() - before < .5
        assert worker.isRunning()
        assert resource in barrier._resources
        assert worker.isInterruptionRequested()
        release.set()
        qtbot.waitUntil(lambda: resource not in barrier._resources)
        assert not results
        if isValid(controller):
            assert controller._worker is None
            receipt = controller.operation_status(operation_id)
            assert receipt['state'] == 'cancelled' and receipt['cleanup_complete'] is True
    finally:
        release.set()
        if isValid(worker):
            worker.wait(3000)
        barrier.forget(resource)
        if isValid(parent):
            parent.deleteLater()


def test_autotune_provider_remains_retained_after_progress_dialog_deleted(qapp, qtbot):
    from screen_selector.cv.auto_tune.llm_dialog import LLMProgressDialog

    entered, release = Event(), Event()
    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = LLMProgressDialog(parent)
    barrier = application_shutdown_barrier()

    def provider(*, cancel_requested):
        entered.set()
        release.wait(3)
        return 'late answer'

    dialog.run_task_async(provider, show_dialog=False)
    thread, worker = dialog._thread, dialog._worker
    resource = dialog._shutdown_thread
    try:
        qtbot.waitUntil(entered.is_set)
        assert barrier.active_task_descriptions(parent)
        dialog.deleteLater()
        qtbot.waitUntil(lambda: not isValid(dialog))
        assert resource in barrier._resources
        assert thread.isRunning()
        assert worker._cancel_requested()
        release.set()
        qtbot.waitUntil(lambda: resource not in barrier._resources)
    finally:
        release.set()
        if isValid(thread):
            thread.wait(3000)
        barrier.forget(resource)
        if isValid(dialog):
            dialog.deleteLater()


def test_temporal_export_finishes_files_after_widget_destruction(qapp, qtbot):
    from screen_selector.cv.panel.video_workspace import VideoCvWorkspace

    entered, release, written = Event(), Event(), Event()

    class ExportHost(QWidget):
        _start_export = VideoCvWorkspace._start_export
        _clear_export_worker = VideoCvWorkspace._clear_export_worker
        _export_finished = VideoCvWorkspace._export_finished

        def _on_failed(self, message):
            pytest.fail(message)

    host = ExportHost()
    host._export_thread = host._export_worker = None
    host.export_json_btn = QPushButton(host)
    host.export_preview_btn = QPushButton(host)
    host.status_label = QLabel(host)

    def write_files():
        entered.set()
        release.wait(3)
        written.set()
        return 'fixture.json'

    host._start_export(write_files)
    thread, worker = host._export_thread, host._export_worker
    barrier = application_shutdown_barrier()
    resource = host._export_retained
    try:
        qtbot.waitUntil(entered.is_set)
        assert barrier.active_task_descriptions(host)
        host.deleteLater()
        qtbot.waitUntil(lambda: not isValid(host))
        assert resource in barrier._resources
        assert thread.isRunning()
        release.set()
        qtbot.waitUntil(lambda: resource not in barrier._resources)
        assert written.is_set()
    finally:
        release.set()
        if isValid(thread):
            thread.wait(3000)
        barrier.forget(resource)
        if isValid(host):
            host.deleteLater()
