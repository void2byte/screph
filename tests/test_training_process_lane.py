"""Bounded fake ownership and one lightweight selected-Python Qt fixture."""
from dataclasses import replace
import io
import json
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QThread, QTimer, Qt
from shiboken6 import delete
import pytest

from learning_workspace.training_process_lane import TrainingProcessLane
from learning_workspace.training_process_worker import TrainingProcessRequest, TrainingProcessWorker, MAX_LINE_BYTES
from learning_workspace.training_supervisor_guard import AttachedSupervisorGuard
from screph_process.linux_process_identity import LinuxProcessBirth, LinuxProcessBirthResult, LinuxProcessBirthState
from screph_process.linux_scope_contracts import LinuxScopeTargetIdentity
from screph_process.linux_scope_recovery import LinuxScopeRecoveryIdentity, LinuxScopeRecoveryResult
from runtime.qt_jobs import QtJobController, JobStatus
from training_experiments.run_control import RunState
from training_experiments.run_control.contracts import ProcessIdentity


def request(tmp_path, **values):
    base = TrainingProcessRequest(1, "runtime-probe", (sys.executable, "-c", "pass"),
                                  str(tmp_path), (), cleanup_seconds=0.15)
    return replace(base, **values)


class Pipe:
    def __init__(self, data=b"", *, blocked=False, close_error=False):
        self.data = data
        self.release = threading.Event()
        if not blocked:
            self.release.set()
        self.closed = False
        self.close_error = close_error
        self.close_calls = 0

    def read(self, limit):
        self.release.wait()
        chunk, self.data = self.data[:limit], self.data[limit:]
        return chunk

    def close(self):
        self.close_calls += 1
        self.closed = True
        if self.close_error:
            raise OSError("close made the wrapper closed, but release is uncertain")


class Owner:
    def __init__(self, output=b'{"event":"completed","kind":"runtime_probe","result":{}}\n', *, alive=False):
        self.stdin = io.BytesIO()
        self.stdout = Pipe(output)
        self.stderr = Pipe()
        self.process = self
        self.calls = []
        self.stop_intent = threading.Event()
        self.target_status = SimpleNamespace(identity=SimpleNamespace(pid=13, start_ticks=21),
                                            exit_receipt=None if alive else SimpleNamespace(returncode=0), error_code=None)
        self.finish_allowed = True
        self.release_readers_on_stop = True
        self.start_entered = threading.Event()
        self.start_release = threading.Event()
        self.start_release.set()
        self.activated = False

    def start(self, command, **kwargs):
        self.calls.append(("start", threading.get_ident(), tuple(command)))
        self.start_entered.set()
        self.start_release.wait()
        self.activated = not self.stop_intent.is_set()
        callback = kwargs.get("before_activate")
        if callback:
            callback(self.target_status.identity)

    def request_stop(self):
        self.stop_intent.set()

    def poll_target_status(self):
        self.calls.append(("poll", threading.get_ident()))
        return self.target_status

    def has_exited(self):
        return self.target_status.exit_receipt is not None

    def signal_stop(self):
        self.calls.append(("signal", threading.get_ident()))
        if self.release_readers_on_stop:
            self.stdout.release.set()
            self.stderr.release.set()

    def finish(self, **kwargs):
        self.calls.append(("finish", threading.get_ident()))
        return self.finish_allowed


def start_fake(qtbot, tmp_path, owner, **options):
    ui = QObject()
    lane = TrainingProcessLane(ui)
    results = []
    lane.finished.connect(results.append)
    lane.start(request(tmp_path), owner_factory=lambda: owner, platform="linux", **options)
    return ui, lane, results


def finish_fake(qtbot, ui, lane, results):
    qtbot.waitUntil(lambda: bool(results), timeout=5000)
    assert lane.cleanup_complete is True
    lane.close()
    ui.deleteLater()


def test_inert_worker_and_lane_stop_before_dispatch_releases_lease(qtbot, tmp_path):
    called = []
    worker = TrainingProcessWorker(request(tmp_path), owner_factory=lambda: called.append("owner"),
                                   lease_cleanup=lambda: called.append("lease") or True)
    assert called == [] and worker.cleanup_complete is False
    worker.request_stop()
    worker.run()
    assert called == ["lease"]
    assert worker.cleanup_complete is True and worker.result.cancelled is True


def test_native_calls_and_temporary_cleanup_are_off_gui(qtbot, tmp_path):
    owner, released = Owner(), []
    main = threading.get_ident()
    ui, lane, results = start_fake(qtbot, tmp_path, owner,
                                  lease_cleanup=lambda: released.append(threading.get_ident()) or True)
    finish_fake(qtbot, ui, lane, results)
    assert results[0].exit_code == 0 and results[0].error_code is None
    assert all(call[1] != main for call in owner.calls)
    assert released and released[0] != main
    assert owner.stdout.close_calls == owner.stderr.close_calls == 1


def test_cleanup_failure_retains_same_owner_until_explicit_retry(qtbot, tmp_path):
    owner = Owner()
    owner.finish_allowed = False
    ui, lane, results = start_fake(qtbot, tmp_path, owner)
    qtbot.waitUntil(lambda: lane.cleanup_error_code == "training_tree_cleanup_incomplete")
    original_worker, original_thread = lane._worker, lane._thread
    assert not results and lane.cleanup_complete is False
    assert owner.stdout.close_calls == 0
    owner.finish_allowed = True
    assert lane.retry_cleanup() is True
    finish_fake(qtbot, ui, lane, results)
    assert original_worker.result is results[0]
    assert sum(call[0] == "start" for call in owner.calls) == 1
    assert original_worker.cleanup_complete is True


def test_tree_empty_does_not_release_pending_reader_or_lease(qtbot, tmp_path):
    owner, leases = Owner(), []
    owner.stdout = Pipe(blocked=True)
    owner.release_readers_on_stop = False
    ui, lane, results = start_fake(qtbot, tmp_path, owner,
                                  lease_cleanup=lambda: leases.append(True) or True)
    qtbot.waitUntil(lambda: lane.cleanup_error_code == "training_reader_cleanup_incomplete")
    assert not results and not leases and lane.cleanup_complete is False
    owner.stdout.release.set()
    lane.retry_cleanup()
    finish_fake(qtbot, ui, lane, results)
    assert leases == [True]


def test_deleted_gui_owner_remains_retained_until_native_end(qtbot, tmp_path):
    owner = Owner(alive=True)
    owner.finish_allowed = False
    ui, lane, results = start_fake(qtbot, tmp_path, owner)
    assert owner.start_entered.wait(2)
    delete(ui)
    qtbot.waitUntil(lambda: lane.cleanup_error_code == "training_tree_cleanup_incomplete")
    assert lane in lane._registry.lanes and not results
    owner.finish_allowed = True
    # Real modeless action survives destruction of the original GUI owner.
    assert lane._notice.dialog is not None
    qtbot.mouseClick(lane._notice.dialog.retry_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: lane.cleanup_complete is True)
    assert not results


def test_finished_signal_is_not_native_qthread_end(qtbot, tmp_path):
    owner = Owner(alive=True)
    ui, lane, results = start_fake(qtbot, tmp_path, owner)
    assert owner.start_entered.wait(2)
    lane._thread.finished.emit()
    lane._poll()
    assert not results and lane.cleanup_complete is False
    lane.request_stop()
    finish_fake(qtbot, ui, lane, results)


def test_stop_during_native_start_is_latched_before_activation(qtbot, tmp_path):
    owner = Owner(alive=True)
    owner.start_release.clear()
    ui, lane, results = start_fake(qtbot, tmp_path, owner)
    assert owner.start_entered.wait(2)
    start = time.monotonic()
    lane.request_stop()
    assert time.monotonic() - start < 0.1
    owner.start_release.set()
    finish_fake(qtbot, ui, lane, results)
    assert owner.activated is False


@pytest.mark.parametrize("data,code", [
    (b"x" * (MAX_LINE_BYTES + 1) + b"\n", "training_protocol_failed"),
    (b'{"event":"completed"}\n{"event":"completed"}\n', "training_protocol_failed"),
    (b"not-json\n", "training_protocol_failed"),
], ids=["oversized", "duplicate", "malformed"])
def test_bounded_event_protocol_failure_keeps_cleanup(qtbot, tmp_path, data, code):
    ui, lane, results = start_fake(qtbot, tmp_path, Owner(data))
    finish_fake(qtbot, ui, lane, results)
    assert results[0].error_code == code


def test_event_flood_is_finite_and_never_allocates_unbounded_gui_mail(qtbot, tmp_path):
    worker = TrainingProcessWorker(request(tmp_path), platform="linux")
    for _ in range(16):
        worker._consume("stdout", b'{"event":"phase"}\n')
    with pytest.raises(RuntimeError, match="training_event_flood"):
        worker._consume("stdout", b'{"event":"phase"}\n')
    assert worker.events.qsize() == 16


@pytest.mark.parametrize("mode", ["json_events", "json_result"])
def test_failed_output_discards_further_bytes_during_cleanup(tmp_path, mode):
    worker = TrainingProcessWorker(request(tmp_path, output_mode=mode, max_result_bytes=32))
    first = b"x" * (MAX_LINE_BYTES + 1) if mode == "json_events" else b"x" * 33
    worker._chunks.put_nowait(("stdout", first))
    worker._drain()
    assert worker._error_code == "training_protocol_failed"
    for _ in range(128):
        worker._chunks.put_nowait(("stdout", b"x" * 8192))
        worker._drain()
        assert len(worker._stdout) == 0
    assert worker.events.empty() and worker._completed is None


def test_linux_pipe_close_failure_cannot_be_repaired_by_closed_wrapper(tmp_path):
    owner = Owner()
    owner.stdout = Pipe(close_error=True)
    worker = TrainingProcessWorker(request(tmp_path), platform="linux")
    worker.owner = owner
    worker._take_pipes()
    worker._exit_code = 0
    assert worker._cleanup() is False
    assert owner.stdout.closed is True and owner.stdout.close_calls == 1
    assert owner.stderr.close_calls == 1
    owner.stdout.close_error = False
    assert worker._cleanup() is False
    assert owner.stdout.close_calls == 1 and worker.cleanup_complete is False


def test_prepared_json_result_publication_once_before_retryable_lease(qtbot, tmp_path):
    owner = Owner(b'{"result":42}\n')
    published, phases = [], []
    lease_allowed = threading.Event()
    value_request = request(tmp_path, stage="evaluation", output_mode="json_result", max_result_bytes=32)

    def prepare(value):
        phases.append("prepare")
        return replace(value, command=(*value.command, "--spec", str(tmp_path / "spec.json")))

    def publish(value):
        assert owner.stdout.close_calls == 1
        published.append(value)
        return {"published": value}

    worker = TrainingProcessWorker(value_request, prepare=prepare, post_cleanup=publish,
                                   owner_factory=lambda: owner, platform="linux",
                                   lease_cleanup=lambda: lease_allowed.is_set())
    ui = QObject()
    lane = TrainingProcessLane(ui, worker_factory=lambda *_args, **_kwargs: worker)
    results = []
    lane.finished.connect(results.append)
    lane.start(value_request)
    qtbot.waitUntil(lambda: lane.cleanup_error_code == "training_lease_cleanup_incomplete")
    assert published == [{"result": 42}] and not results
    lease_allowed.set()
    lane.retry_cleanup()
    finish_fake(qtbot, ui, lane, results)
    assert published == [{"result": 42}] and phases == ["prepare"]
    assert results[0].request is value_request and results[0].value == {"published": {"result": 42}}
    assert results[0].error_code is None


def test_no_publication_after_nonzero_target_exit(qtbot, tmp_path):
    owner, published = Owner(b'{"valid":true}\n'), []
    owner.target_status.exit_receipt.returncode = 1
    value_request = request(tmp_path, stage="inference", output_mode="json_result")
    worker = TrainingProcessWorker(value_request, post_cleanup=lambda value: published.append(value),
                                   owner_factory=lambda: owner, platform="linux")
    worker.run()
    assert worker.result.error_code == "training_worker_failed" and not published


def test_non_supervisor_activation_does_not_need_durable_inner_guard(tmp_path):
    owner = Owner(b'{"value":true}\n')
    value_request = request(tmp_path, stage="sam2", output_mode="json_result", activation_token="activate:one")
    worker = TrainingProcessWorker(value_request, owner_factory=lambda: owner, platform="linux")
    worker.run()
    assert worker._admitted is False and worker.cleanup_complete is True
    assert worker.result.error_code is None
    assert owner.stdin.closed is True


def test_qtjob_resource_cleanup_retains_original_thread_and_reports_failure(qtbot, tmp_path):
    owner = Owner()
    owner.finish_allowed = False
    worker = TrainingProcessWorker(request(tmp_path), owner_factory=lambda: owner, platform="linux")
    controller = QtJobController()
    results = []
    controller.finished.connect(results.append)

    def execute(_request, _token):
        worker.run()
        if worker.result.error_code:
            raise RuntimeError(worker.result.message)
        return worker.result.completed_event

    controller.start("learning.resource", execute, resource=worker)
    qtbot.waitUntil(lambda: controller.cleanup_error_code == "training_tree_cleanup_incomplete")
    assert not results and controller.cleanup_complete is False
    controller.request_shutdown()
    owner.finish_allowed = True
    controller.retry_cleanup()
    qtbot.waitUntil(lambda: controller.cleanup_complete is True)
    assert not results  # Shutdown revokes publication, not ownership.


def test_deleted_qtjob_ui_keeps_modeless_same_owner_retry(qtbot, tmp_path):
    owner = Owner()
    owner.finish_allowed = False
    worker = TrainingProcessWorker(request(tmp_path), owner_factory=lambda: owner, platform="linux")
    controller = QtJobController()
    results = []
    controller.finished.connect(results.append)
    controller.start("orphan.cleanup", lambda *_args: worker.run(), resource=worker)
    registry, original = controller._registry, controller._thread
    qtbot.waitUntil(lambda: original in registry.notices)
    delete(controller)
    notice = registry.notices[original]
    notice.dialog.close()
    qtbot.keyClick(notice.dialog, Qt.Key.Key_Escape)
    assert notice.dialog.isVisible() and notice.locked is True
    assert original in registry.jobs and worker.cleanup_complete is False
    same_dialog = notice.dialog
    registry.poll()
    assert notice.dialog is same_dialog
    owner.finish_allowed = True
    qtbot.mouseClick(notice.dialog.retry_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: original not in registry.jobs)
    assert worker.cleanup_complete is True and not results
    assert sum(call[0] == "start" for call in owner.calls) == 1


def test_cleanup_notice_retranslates_and_has_no_resource_authority(qtbot):
    from ui_common.cleanup_notice import CleanupNotice
    retries = []
    notice = CleanupNotice(QObject(), lambda: retries.append(True))
    notice.present("original_cleanup_pending")
    dialog = notice.dialog
    dialog.setWindowTitle("stale")
    dialog.retry_button.setText("stale")
    dialog.message.setText("stale")
    QCoreApplication.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
    assert dialog.windowTitle() != "stale" and dialog.retry_button.text() != "stale"
    assert "original_cleanup_pending" in dialog.message.text()
    assert "исходного владельца" not in dialog.message.text()
    qtbot.mouseClick(dialog.retry_button, Qt.MouseButton.LeftButton)
    assert retries == [True] and notice.resolved is False
    notice.clear()


def test_orphan_notice_allows_quit_admission_then_keeps_retry_reachable(qtbot, monkeypatch):
    from ui_common.application_shutdown import ApplicationShutdownBarrier
    from ui_common.cleanup_notice import CleanupNotice
    app = QCoreApplication.instance()
    exited, retries = [], []
    barrier = ApplicationShutdownBarrier(app, exit_callback=lambda: exited.append(True))
    monkeypatch.setattr(app, "_application_shutdown_barrier", barrier)
    notice = CleanupNotice(barrier, lambda: retries.append(True))
    notice.present("original_cleanup_pending", closing=True)
    resource = object()
    complete = False
    barrier.retain(resource, request_stop=lambda: notice.present(notice.code, closing=True),
                   is_stopped=lambda: complete)
    try:
        dialog = notice.dialog
        dialog.close()
        assert dialog.isVisible() and not barrier.quitting
        assert barrier.eventFilter(app, QEvent(QEvent.Type.Quit)) is True
        assert barrier.quitting and barrier.snapshot()["resource_count"] == 1
        assert notice.dialog is dialog and dialog.isVisible() and not exited
        qtbot.mouseClick(dialog.retry_button, Qt.MouseButton.LeftButton)
        assert retries == [True] and not exited
        complete = True
        notice.clear()
        assert barrier.forget(resource)
        qtbot.waitUntil(lambda: exited == [True])
    finally:
        notice.clear()
        barrier._timer.stop()
        app.removeEventFilter(barrier)
        app.aboutToQuit.disconnect(barrier._emergency_stop)
        barrier.deleteLater()


@pytest.mark.parametrize("status_error,exit_code,expected", [
    ("target_status_protocol_error", 0, "training_target_status_failed"),
    (None, 7, "training_worker_failed"),
])
def test_late_cancel_does_not_hide_status_or_natural_exit_failure(qtbot, tmp_path, status_error, exit_code, expected):
    owner = Owner(b'{"value":true}\n')
    owner.start_release.clear()
    owner.target_status.error_code = status_error
    owner.target_status.exit_receipt.returncode = exit_code
    ui = QObject()
    lane = TrainingProcessLane(ui)
    results = []
    lane.finished.connect(results.append)
    lane.start(request(tmp_path, stage="inference", output_mode="json_result"),
               owner_factory=lambda: owner, platform="linux")
    assert owner.start_entered.wait(2)
    lane.request_stop()
    owner.start_release.set()
    finish_fake(qtbot, ui, lane, results)
    assert results[0].cancelled is True and results[0].error_code == expected


@pytest.mark.parametrize("data,expected", [
    (b'{"value":', None),
    (b"malformed complete reply\n", "training_result_invalid"),
    (b"{}\n{}\n", "training_result_invalid"),
])
def test_forced_cancel_partial_fact_survives_cleanup_retry(qtbot, tmp_path, data, expected):
    owner = Owner(data, alive=True)
    owner.finish_allowed = False
    original_signal = owner.signal_stop

    def signal():
        original_signal()
        owner.target_status.error_code = "target_status_unknown"

    owner.signal_stop = signal
    ui = QObject()
    lane = TrainingProcessLane(ui)
    results = []
    lane.finished.connect(results.append)
    lane.start(request(tmp_path, stage="inference", output_mode="json_result"),
               owner_factory=lambda: owner, platform="linux")
    assert owner.start_entered.wait(2)
    lane.request_stop()
    qtbot.waitUntil(lambda: lane.cleanup_error_code == "training_tree_cleanup_incomplete")
    assert lane._worker._forced_cancel_observed_alive is True
    owner.finish_allowed = True
    lane.retry_cleanup()
    finish_fake(qtbot, ui, lane, results)
    assert results[0].cancelled is True and results[0].error_code == expected


def test_qtjob_cancelled_before_dispatch_still_enters_resource_cleanup(qtbot, tmp_path):
    leases = []
    worker = TrainingProcessWorker(request(tmp_path), lease_cleanup=lambda: leases.append(True) or True)
    worker.request_stop()
    controller = QtJobController()
    results = []
    controller.finished.connect(results.append)
    controller.start("resource.cleanup", lambda *_args: worker.run(), resource=worker)
    controller.cancel()
    qtbot.waitUntil(lambda: controller.cleanup_complete is True)
    assert worker.cleanup_complete is True and leases == [True]
    assert results[0].status is JobStatus.CANCELLED


def test_lane_start_failure_retains_temporary_lease_for_same_thread_retry(qtbot, tmp_path):
    from learning_workspace.training_process_lane import _ProcessThread
    calls, leases = [], []

    class FailOnce(_ProcessThread):
        def start(self):
            calls.append(self)
            if len(calls) == 1:
                raise RuntimeError("injected native thread start failure")
            super().start()

    ui = QObject()
    lane = TrainingProcessLane(ui, thread_factory=FailOnce)
    results = []
    lane.finished.connect(results.append)
    with pytest.raises(RuntimeError, match="injected"):
        lane.start(request(tmp_path), lease_cleanup=lambda: leases.append(True) or True)
    lane._poll()
    assert lane.cleanup_complete is False and not leases and not results
    assert lane.retry_cleanup() is True
    finish_fake(qtbot, ui, lane, results)
    assert calls[0] is calls[1] and leases == [True]
    assert results[0].error_code == "training_thread_start_failed"


def test_qtjob_thread_start_failure_can_retry_same_inert_resource(qtbot, tmp_path, monkeypatch):
    from runtime import qt_jobs
    calls, leases = [], []
    original_start = qt_jobs._JobThread.start

    def fail_once(thread):
        calls.append(thread)
        if len(calls) == 1:
            raise RuntimeError("injected start failure")
        return original_start(thread)

    monkeypatch.setattr(qt_jobs._JobThread, "start", fail_once)
    worker = TrainingProcessWorker(request(tmp_path), lease_cleanup=lambda: leases.append(True) or True)
    controller = QtJobController()
    with pytest.raises(RuntimeError, match="injected"):
        controller.start("cleanup", lambda *_args: worker.run(), resource=worker)
    assert not controller.cleanup_complete and not leases
    assert controller.retry_cleanup() is True
    qtbot.waitUntil(lambda: controller.cleanup_complete is True)
    assert calls[0] is calls[1] and leases == [True]


def test_partial_prepare_failure_releases_lease_and_preserves_primary(tmp_path):
    calls = []

    def prepare(_request):
        calls.append("allocated")
        raise OSError("original prepare failure")

    worker = TrainingProcessWorker(request(tmp_path), prepare=prepare,
                                   owner_factory=lambda: calls.append("native"),
                                   lease_cleanup=lambda: calls.append("released") or True)
    worker.run()
    assert calls == ["allocated", "released"]
    assert worker.result.error_code == "training_process_failed"
    assert worker.result.message == "original prepare failure"


def guard_context(tmp_path, **overrides):
    identity = LinuxScopeRecoveryIdentity(1, "1" * 32, "2" * 32, "test.scope", "3" * 32,
                                          "4" * 32, 31, "/user.slice/test.scope", 42, 0, 31)
    birth = LinuxProcessBirth(13, 21, "1" * 32, "2" * 32, 51)
    spec = SimpleNamespace(attempt_id="attempt:test", launch_nonce="launch:test",
                           publication=SimpleNamespace(run_id="run:test"))
    execution = SimpleNamespace(attempt_id=spec.attempt_id, cleanup_proven=False, containment=identity)
    snapshot = SimpleNamespace(run_id=spec.publication.run_id, attempt_id=spec.attempt_id,
                               execution=execution, is_terminal=False, run_state=RunState.RUNNING,
                               process_identity=ProcessIdentity(birth, spec.launch_nonce, spec.attempt_id))
    for key, value in overrides.items():
        setattr(snapshot, key, value)
    calls = []
    store = SimpleNamespace(snapshot=lambda: snapshot, request_cancel=lambda: calls.append("cancel"))
    return identity, birth, spec, snapshot, store, calls


@pytest.mark.parametrize("state,code", [
    (LinuxProcessBirthState.MATCHED, "process_birth_matched"),
    (LinuxProcessBirthState.UNKNOWN, "process_birth_namespace_changed"),
])
def test_guardian_death_never_proves_supervisor_absence_or_pre_activation_empty(tmp_path, state, code):
    identity, birth, spec, snapshot, store, calls = guard_context(tmp_path)
    guard = AttachedSupervisorGuard(store, spec,
        birth_probe=lambda *_args, **_kwargs: LinuxProcessBirthResult(state, code),
        recovery_probe=lambda *_args, **_kwargs: calls.append("unsafe probe") or LinuxScopeRecoveryResult(True, "recovery_empty"))
    native = LinuxScopeTargetIdentity(birth.pid, birth.start_ticks, "7" * 32)
    assert guard(supervisor_exited=False, guardian_exited=True, target_identity=native) is False
    assert not calls


def test_crashed_original_supervisor_absence_allows_read_only_inner_probe(tmp_path):
    identity, birth, spec, snapshot, store, calls = guard_context(tmp_path)
    guard = AttachedSupervisorGuard(store, spec,
        birth_probe=lambda *_args, **_kwargs: LinuxProcessBirthResult(LinuxProcessBirthState.ABSENT, "process_birth_exited"),
        recovery_probe=lambda value, **_kwargs: calls.append(value) or LinuxScopeRecoveryResult(True, "recovery_empty"))
    native = LinuxScopeTargetIdentity(birth.pid, birth.start_ticks, "7" * 32)
    assert guard(supervisor_exited=False, guardian_exited=True, target_identity=native) is True
    assert calls == [identity]


def test_numeric_target_mismatch_cannot_adopt_saved_supervisor_birth(tmp_path):
    identity, birth, spec, snapshot, store, calls = guard_context(tmp_path)
    guard = AttachedSupervisorGuard(store, spec,
        birth_probe=lambda *_args, **_kwargs: calls.append("birth") or LinuxProcessBirthResult(LinuxProcessBirthState.ABSENT, "process_birth_exited"),
        recovery_probe=lambda *_args, **_kwargs: calls.append("scope") or LinuxScopeRecoveryResult(True, "recovery_empty"))
    assert guard(supervisor_exited=False, guardian_exited=True,
                 target_identity=LinuxScopeTargetIdentity(birth.pid, birth.start_ticks + 1, "7" * 32)) is False
    assert not calls


def test_admitted_preparing_without_original_inner_identity_is_unknown(tmp_path):
    _identity, _birth, spec, snapshot, store, calls = guard_context(tmp_path)
    snapshot.execution.containment = None
    snapshot.run_state = RunState.QUEUED
    guard = AttachedSupervisorGuard(store, spec, recovery_probe=lambda *_args, **_kwargs: calls.append("probe"))
    assert guard(supervisor_exited=True) is False and not calls
    assert guard.cancel() is False and not calls


def test_guard_rechecks_layout_identity_and_probe_only_on_explicit_retry(tmp_path):
    identity, birth, spec, snapshot, store, calls = guard_context(tmp_path)
    clean = threading.Event()
    guard = AttachedSupervisorGuard(store, spec, recovery_probe=lambda *_args, **_kwargs:
        calls.append("probe") or LinuxScopeRecoveryResult(clean.is_set(), "recovery_empty" if clean.is_set() else "recovery_populated"))
    assert guard(supervisor_exited=True) is False
    clean.set()
    assert guard(supervisor_exited=True) is False and calls == ["probe"]
    guard.reset_probe()
    assert guard(supervisor_exited=True) is True and calls == ["probe", "probe"]
    snapshot.attempt_id = "attempt:replacement"
    with pytest.raises(RuntimeError, match="attempt changed"):
        guard(supervisor_exited=True)


def test_windows_crashed_preparing_supervisor_can_prove_original_outer_job(tmp_path):
    class Guard:
        def __call__(self, **_kwargs):
            return False
        def reset_probe(self):
            pass
        def cancel(self):
            return False

    owner = Owner()
    owner.target_status.exit_receipt.returncode = 1
    value_request = request(tmp_path, stage="attached-supervisor", activation_token="launch:test")
    guard = Guard()
    worker = TrainingProcessWorker(value_request, owner_factory=lambda: owner, platform="win32",
                                   inner_guard=guard, cancel_inner=guard.cancel)
    worker.run()
    assert worker.cleanup_complete is True and worker.result.exit_code == 1
    assert any(call[0] == "finish" for call in owner.calls)


@pytest.mark.skipif(sys.platform != "win32", reason="Owned native Windows fixture")
def test_selected_python_native_lane_is_responsive_and_returns_after_full_cleanup(qtbot, tmp_path):
    ui, results, ticks = QObject(), [], []
    lane = TrainingProcessLane(ui)
    lane.finished.connect(results.append)
    script = 'import json,time;time.sleep(.1);print(json.dumps({"event":"completed","result":{"value":7}}),flush=True)'
    value_request = request(tmp_path, command=(sys.executable, "-I", "-u", "-c", script), cleanup_seconds=2.0)
    timer = QTimer()
    timer.setInterval(5)
    timer.timeout.connect(lambda: ticks.append(True))
    timer.start()
    lane.start(value_request)
    finish_fake(qtbot, ui, lane, results)
    timer.stop()
    assert len(ticks) >= 3
    assert results[0].error_code is None and results[0].exit_code == 0
    assert results[0].completed_event["result"] == {"value": 7}
