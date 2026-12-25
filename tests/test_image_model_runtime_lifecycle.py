"""Synthetic Preview cancellation and exact retained-cleanup boundaries."""
from __future__ import annotations

import threading
import time

import pytest

from runtime.control import AckStatus, RuntimeControlError
from runtime.ml import model_target
from runtime.ml.model_target import MODEL_CLASSIFICATION_CHANNEL, MODEL_RUNTIME_TARGET_ID
from runtime.ml.streaming_inference.contracts import (
    StreamingInferenceCancelledError, StreamingInferenceWorkerError,
)
from runtime.workbench import (
    RuntimeCatalogContext, RuntimeTargetCatalog, RunInspectionController,
)
from test_image_model_runtime_target import (
    _FakeModelSession, _FiniteSourceProvider, _FiniteSourceSession,
    _model_configuration, _source,
)


TASK = "classification.single_label.v1"


def wait_until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.003)
    raise AssertionError("Preview lifecycle did not reach the expected boundary")


class TrackedSource(_FiniteSourceSession):
    def __init__(self, *args):
        super().__init__(*args)
        self.reader_thread = None
        self.close_threads = []
        self.release_allowed = True
        self.reported_proof = True
        self.close_entered = threading.Event()

    def read_next(self, timeout=None):
        self.reader_thread = threading.get_ident()
        return super().read_next(timeout)

    def close(self, reason):
        self.close_threads.append(threading.get_ident())
        self.close_entered.set()
        if not self.release_allowed:
            raise RuntimeError("original source release failed")
        super().close(reason)
        self.cleanup_complete = self.reported_proof


class TrackedProvider(_FiniteSourceProvider):
    def __init__(self, frame_count, source_type):
        super().__init__(frame_count)
        self.source_type = source_type

    def open_source(self, spec, *, session_id):
        session = self.source_type(spec, session_id, self._frame_count)
        self.sessions.append(session)
        return session


class BlockingModel(_FakeModelSession):
    block = "open"
    outcome = "cancel"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.entered = threading.Event()
        self.release = threading.Event()
        self.native_lock = threading.RLock()
        self.open_thread = None

    def _blocked(self):
        with self.native_lock:
            self.entered.set()
            assert self.release.wait(3.0), "test did not release the synthetic native call"
            if self.outcome == "error":
                self.error_code = "streaming_protocol_invalid"
                raise StreamingInferenceWorkerError("real result protocol failure")
            if self.outcome == "cancel" and self.stop_requested:
                raise StreamingInferenceCancelledError()

    def open(self):
        self.open_thread = threading.get_ident()
        if self.block == "open":
            self._blocked()
        super().open()

    def infer(self, frame):
        if self.block == "infer":
            self._blocked()
        return super().infer(frame)


class Preview:
    def __init__(self, tmp_path, *, source_type=TrackedSource,
                 model_type=_FakeModelSession, frame_count=1):
        configuration = _model_configuration(tmp_path, TASK)
        self.sources = TrackedProvider(frame_count, source_type)
        self.models = []

        def factory(config, *, frame_capacity):
            session = model_type(config, task_ref=TASK, model_id="model:exact",
                                 frame_capacity=frame_capacity)
            self.models.append(session)
            return session

        provider = model_target.ImageModelRuntimeTargetProvider(
            source_provider=self.sources, inference_session_factory=factory)
        self.controller = RunInspectionController(
            RuntimeTargetCatalog((provider,)),
            RuntimeCatalogContext(program_mode="general", source=_source(),
                target_configurations={MODEL_RUNTIME_TARGET_ID: configuration}))
        self.controller.open_selected(configuration=configuration)
        self.handle = self.controller._handle
        self.backend = self.handle.control_client._backend
        self.session = self.controller.state.session
        self.finish_release = None

    def state(self):
        return self.backend.get_state(self.session).state

    def start(self):
        return self.controller.submit_action("start")

    def stop(self):
        return self.controller.submit_action("stop")

    def dispose(self):
        if self.finish_release is not None:
            self.finish_release.set()
        for source in self.sources.sessions:
            source.release_allowed = True
            source.reported_proof = True
        for inference in self.models:
            if isinstance(inference, BlockingModel):
                inference.release.set()
        self.backend._stop_requested.set()
        self.backend._cleanup_retry.set()
        worker = self.backend._worker
        if worker is not None and worker.ident is not None:
            worker.join(3.0)
            assert not worker.is_alive(), "synthetic Preview retained a live reader"
        self.controller.close()


def test_stop_cancels_published_startup_owner_without_waiting_for_native_lock(tmp_path):
    preview = Preview(tmp_path, model_type=BlockingModel)
    try:
        assert not preview.models and not preview.sources.sessions
        preview.start()
        wait_until(lambda: bool(preview.models))
        inference = preview.models[0]
        assert inference.entered.wait(2.0)
        assert preview.backend._inference_session is inference
        assert preview.backend._source_session is preview.sources.sessions[0]
        caller = threading.get_ident()
        began = time.monotonic()
        assert preview.stop().status is AckStatus.ACCEPTED
        assert time.monotonic() - began < 0.2
        assert inference.stop_requested and preview.sources.sessions[0].stop_requested
        assert inference.open_thread != caller
        assert preview.state()["cleanup_pending"] is True
        inference.release.set()
        wait_until(lambda: preview.state()["state"] == "stopped")
        assert inference.cleanup_complete is True
        assert preview.state()["terminal_receipt"] is False
        assert preview.backend._worker is None
    finally:
        preview.dispose()


@pytest.mark.parametrize("outcome, terminal", [("prediction", "stopped"), ("error", "error")])
def test_stop_rejects_late_prediction_and_preserves_real_infer_error(tmp_path, outcome, terminal):
    class Model(BlockingModel):
        block = "infer"
    Model.outcome = outcome
    preview = Preview(tmp_path, model_type=Model)
    try:
        preview.start()
        wait_until(lambda: bool(preview.models))
        inference = preview.models[0]
        assert inference.entered.wait(2.0)
        began = time.monotonic()
        preview.stop()
        assert time.monotonic() - began < 0.2
        inference.release.set()
        wait_until(lambda: preview.state()["state"] == terminal)
        inspection = preview.handle.inspection_port.snapshot(preview.session.session_id)
        assert MODEL_CLASSIFICATION_CHANNEL not in {sample.channel_id for sample in inspection.latest_samples}
        assert preview.state()["frames_processed"] == 0
        assert preview.state()["terminal_receipt"] is False
        if outcome == "error":
            assert "real result protocol failure" in preview.state()["error"]
        else:
            assert preview.state()["error"] == ""
    finally:
        preview.dispose()


def test_failed_close_retains_reader_handles_and_hub_until_explicit_same_reader_retry(tmp_path, monkeypatch):
    class Source(TrackedSource):
        def __init__(self, *args):
            super().__init__(*args)
            self.release_allowed = False
    preview = Preview(tmp_path, source_type=Source)
    monkeypatch.setattr(model_target, "PREVIEW_DETACH_TIMEOUT", 0.02)
    try:
        preview.start()
        wait_until(lambda: bool(preview.sources.sessions) and preview.sources.sessions[0].close_entered.is_set())
        source = preview.sources.sessions[0]
        reader = preview.backend._worker
        wait_until(lambda: bool(preview.models) and preview.models[0].cleanup_complete is True)
        first_attempts = len(source.close_threads)
        assert preview.state()["state"] == "stopping"
        assert preview.backend._source_session is source
        assert preview.backend._inference_session is preview.models[0]
        assert not preview.backend.describe_target().capabilities[0].available
        with pytest.raises(RuntimeControlError, match="deadline"):
            preview.controller.close()
        assert preview.controller._handle is preview.handle
        assert preview.handle._closed is False
        assert preview.handle.control_client.current_session is not None
        assert preview.handle.inspection_port.snapshot(preview.session.session_id).latest_samples
        assert reader.is_alive() and preview.backend._worker is reader
        wait_until(lambda: len(source.close_threads) > first_attempts)
        attempts = len(source.close_threads)
        time.sleep(0.025)
        assert len(source.close_threads) == attempts  # No automatic cleanup loop.
        source.release_allowed = True
        preview.stop()
        wait_until(lambda: preview.state()["state"] == "error")
        assert "original source release failed" in preview.state()["error"]
        assert set(source.close_threads) == {source.reader_thread}
        assert not reader.is_alive() and preview.backend._worker is None
        assert len(preview.models) == 1 and len(preview.sources.sessions) == 1
        preview.controller.close()
        assert preview.handle._closed is True
        assert preview.session.session_id not in preview.handle.inspection_port._sessions
    finally:
        preview.dispose()


def test_truthy_cleanup_is_not_exact_proof_and_restart_stays_gated(tmp_path):
    class Source(TrackedSource):
        def __init__(self, *args):
            super().__init__(*args)
            self.reported_proof = 1
    preview = Preview(tmp_path, source_type=Source)
    try:
        preview.start()
        wait_until(lambda: bool(preview.sources.sessions) and preview.sources.sessions[0].close_entered.is_set())
        source = preview.sources.sessions[0]
        assert source.cleanup_complete == 1 and source.cleanup_complete is not True
        assert preview.state()["state"] == "stopping"
        with pytest.raises(RuntimeControlError):
            preview.start()
        assert len(preview.models) == 1
        source.reported_proof = True
        preview.stop()
        wait_until(lambda: preview.state()["state"] == "error")
        assert source.cleanup_complete is True and preview.backend._worker is None
    finally:
        preview.dispose()


@pytest.mark.parametrize("missing", [False, True])
def test_finite_source_needs_exact_graceful_terminal_receipt(tmp_path, missing):
    class Model(_FakeModelSession):
        def close(self, reason):
            super().close(reason)
            self.terminal_receipt = False
            if missing:
                del self.terminal_receipt
    preview = Preview(tmp_path, model_type=Model, frame_count=0)
    try:
        preview.start()
        wait_until(lambda: preview.state()["state"] == "error")
        assert preview.state()["terminal_receipt"] is False
        assert preview.models[0].cleanup_complete is True
        assert preview.backend._worker is None
    finally:
        preview.dispose()


def test_cleanup_receipt_cannot_publish_terminal_before_actual_reader_end(tmp_path):
    preview = Preview(tmp_path, frame_count=0)
    pending = threading.Event()
    preview.finish_release = threading.Event()
    original_finish = preview.backend._finish_preview
    def hold_thread(*args):
        original_finish(*args)
        pending.set()
        assert preview.finish_release.wait(3.0)
    preview.backend._finish_preview = hold_thread
    try:
        preview.start()
        assert pending.wait(2.0)
        reader = preview.backend._worker
        assert reader.is_alive()
        assert preview.state()["state"] == "stopping"
        assert preview.state()["terminal_receipt"] is False
        assert preview.backend._inference_session is preview.models[0]
        assert not preview.backend.describe_target().capabilities[0].available
        preview.finish_release.set()
        wait_until(lambda: preview.state()["state"] == "finished")
        assert not reader.is_alive() and preview.backend._worker is None
        assert preview.state()["terminal_receipt"] is True
    finally:
        preview.dispose()


@pytest.mark.parametrize("failure", ["construction", "start"])
def test_thread_launch_failure_keeps_no_fake_active_owner_and_allows_explicit_retry(tmp_path, monkeypatch, failure):
    preview = Preview(tmp_path, frame_count=0)
    thread_type = threading.Thread
    class FailedStart(thread_type):
        def start(self):
            raise RuntimeError("reader launch failed")
    def failed_constructor(*args, **kwargs):
        del args, kwargs
        raise RuntimeError("reader construction failed")
    try:
        with monkeypatch.context() as patch:
            patch.setattr(model_target.threading, "Thread", failed_constructor if failure == "construction" else FailedStart)
            assert preview.start().status is AckStatus.FAILED
        assert preview.state()["state"] == "error"
        assert preview.backend._worker is None
        assert not preview.models and not preview.sources.sessions
        assert preview.backend.describe_target().capabilities[0].available
        preview.start()
        wait_until(lambda: preview.state()["state"] == "finished")
    finally:
        preview.dispose()


def test_partial_thread_start_failure_retains_live_reader_until_actual_end(tmp_path, monkeypatch):
    preview = Preview(tmp_path, frame_count=0)
    completed = threading.Event()
    preview.finish_release = threading.Event()
    finish = preview.backend._finish_preview
    def held_finish(*args):
        finish(*args)
        completed.set()
        assert preview.finish_release.wait(3.0)
    preview.backend._finish_preview = held_finish
    thread_type = threading.Thread
    class PartialStart(thread_type):
        def start(self):
            super().start()
            raise RuntimeError("reader start raised after launch")
    try:
        with monkeypatch.context() as patch:
            patch.setattr(model_target.threading, "Thread", PartialStart)
            assert preview.start().status is AckStatus.FAILED
        assert completed.wait(2.0)
        reader = preview.backend._worker
        assert reader is not None and reader.is_alive()
        assert preview.state()["state"] == "stopping"
        assert not preview.backend.describe_target().capabilities[0].available
        preview.finish_release.set()
        wait_until(lambda: preview.state()["state"] == "error")
        assert "reader start raised after launch" in preview.state()["error"]
        assert not reader.is_alive() and preview.backend._worker is None
    finally:
        preview.dispose()


def test_stop_and_cached_state_do_not_wait_for_owned_handle_close_lock(tmp_path):
    preview = Preview(tmp_path, model_type=BlockingModel)
    failures = []
    closer = None
    def close_handle():
        try:
            preview.handle.close()
        except Exception as exc:
            failures.append(exc)
    try:
        preview.start()
        wait_until(lambda: bool(preview.models))
        inference = preview.models[0]
        assert inference.entered.wait(2.0)
        closer = threading.Thread(target=close_handle, daemon=True)
        closer.start()
        wait_until(lambda: preview.backend._detaching)
        assert not preview.handle._lock.acquire(blocking=False)
        began = time.monotonic()
        assert preview.state()["cleanup_pending"] is True
        assert preview.stop().status is AckStatus.ACCEPTED
        assert time.monotonic() - began < 0.2
        inference.release.set()
        closer.join(2.0)
        assert not closer.is_alive() and failures == []
        assert preview.handle._closed is True
        assert inference.cleanup_complete is True
    finally:
        for inference in preview.models:
            if isinstance(inference, BlockingModel):
                inference.release.set()
        if closer is not None:
            closer.join(2.0)
        preview.dispose()


def test_detach_admission_retires_unstarted_reservation_before_racing_start(tmp_path):
    preview = Preview(tmp_path, frame_count=0)
    starting = threading.Event()
    resume_submit = threading.Event()
    failures = []
    original_dispatch = preview.backend._dispatch_pending_events
    caller = None
    def gate_dispatch():
        original_dispatch()
        if threading.current_thread() is caller and preview.backend._state == "starting":
            starting.set()
            assert resume_submit.wait(3.0)
    preview.backend._dispatch_pending_events = gate_dispatch
    def launch():
        try:
            preview.start()
        except Exception as exc:
            failures.append(exc)  # The controller's follow-up may see detachment.
    caller = threading.Thread(target=launch, daemon=True)
    try:
        caller.start()
        assert starting.wait(2.0)
        preview.controller.close()
        resume_submit.set()
        caller.join(2.0)
        assert not caller.is_alive()
        assert preview.backend._worker is None
        assert not preview.models and not preview.sources.sessions
        assert preview.backend._closed is True
    finally:
        resume_submit.set()
        caller.join(2.0)
        preview.dispose()
