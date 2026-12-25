"""Temporal retains its exact source owner until release is confirmed."""
from __future__ import annotations

import threading
import time
import uuid
from types import SimpleNamespace

import pytest

from runtime.control import ControlCommandEnvelope, RuntimeControlError
from runtime.sources import SourceKind
from runtime.workbench import RuntimeCatalogContext
from screen_selector.capture.application.source_temporal_reader import SourceTemporalFrameReader
from screen_selector.capture.application.temporal_reader import TemporalInputSnapshot, TemporalReadSpec
from screen_selector.cv.temporal import runtime_target as target_module
from screen_selector.cv.temporal.contracts import TemporalProjectBinding
from test_temporal_stream_runtime_target import (
    _FiniteSession,
    _Registry,
    _SourceProvider,
    _configuration,
    _controller,
    _source_spec,
    _wait_terminal,
)


def _wait(predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("Temporal cleanup condition did not settle")


class _ControlledSession(_FiniteSession):
    def __init__(self, spec, session_id, mode, *, hold_close=False, fail_first=False):
        super().__init__(spec, session_id, 0)
        self.owner = threading.current_thread()
        self.mode = mode
        self.hold_close = hold_close
        self.fail_first = fail_first
        self.allow_cleanup = threading.Event()
        self.close_entered = threading.Event()
        self.release_close = threading.Event()
        self.close_calls = []

    def close(self, reason):
        assert threading.current_thread() is self.owner, "cleanup migrated from the original source thread"
        self.close_calls.append(threading.current_thread())
        self.request_stop(reason)
        self.close_entered.set()
        if self.hold_close and len(self.close_calls) == 1:
            assert self.release_close.wait(3), "test did not release held close"
        if self.fail_first and len(self.close_calls) == 1:
            raise OSError("first source suspension failed")
        if not self.allow_cleanup.is_set():
            if self.mode == "error":
                raise OSError("source suspension is still pending")
            return  # No exception is also insufficient without cleanup proof.
        self.closed = True


class _ControlledProvider(_SourceProvider):
    def __init__(self, mode="pending", *, hold_close=False, fail_first=False):
        super().__init__(frame_count=0)
        self.mode, self.hold_close, self.fail_first = mode, hold_close, fail_first

    def open_source(self, spec, *, session_id):
        session = _ControlledSession(
            spec, session_id, self.mode, hold_close=self.hold_close, fail_first=self.fail_first
        )
        self.sessions.append(session)
        return session


def _reader(provider):
    return SourceTemporalFrameReader(
        source_provider=provider, source_spec=_source_spec(SourceKind.WINDOW), session_id="owned-temporal"
    )


def _read_spec(reader):
    return TemporalReadSpec(TemporalInputSnapshot("owned-snapshot", ()), reader.implementation_id)


def test_external_close_between_open_and_first_read_only_signals_original_owner():
    provider = _ControlledProvider()
    reader = _reader(provider)
    opened, retry = threading.Event(), threading.Event()
    errors = []

    def owner():
        try:
            reader.open(_read_spec(reader))
            provider.sessions[0].allow_cleanup.set()
            opened.set()
            assert retry.wait(3)
            reader.close("original_owner_cleanup")
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=owner)
    thread.start()
    try:
        assert opened.wait(1)
        source = provider.sessions[0]
        reader.close("external_stop_before_first_read")
        assert source.stop_requested and source.close_calls == []
        assert not reader.cleanup_complete and reader._source_session is source
        assert reader._reader_thread is thread
    finally:
        retry.set()
        thread.join(3)
    assert not thread.is_alive() and not errors
    assert reader.cleanup_complete and source.close_calls == [thread]


@pytest.mark.parametrize("mode", ["pending", "error"])
def test_reader_retains_source_when_close_does_not_prove_cleanup(mode):
    provider = _ControlledProvider(mode)
    reader = _reader(provider)
    failed, retry = threading.Event(), threading.Event()
    errors = []

    def owner():
        try:
            reader.open(_read_spec(reader))
            with pytest.raises((RuntimeError, OSError)):
                reader.close("first_cleanup")
            failed.set()
            assert retry.wait(3)
            reader.close("original_owner_retry")
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=owner)
    thread.start()
    try:
        assert failed.wait(1)
        source = provider.sessions[0]
        assert reader._source_session is source and not reader.cleanup_complete
        with pytest.raises(RuntimeError, match="already open"):
            reader.open(_read_spec(reader))
        reader.request_stop("external_retry_intent")
        source.allow_cleanup.set()
    finally:
        retry.set()
        thread.join(3)
    assert not thread.is_alive() and not errors
    assert reader.cleanup_complete and reader._source_session is None
    assert source.close_calls == [thread, thread] and len(provider.sessions) == 1


def test_reader_cleanup_status_and_stop_do_not_wait_for_delayed_close():
    provider = _ControlledProvider(hold_close=True)
    reader = _reader(provider)
    observed = threading.Event()
    errors, snapshots = [], []

    def owner():
        try:
            reader.open(_read_spec(reader))
            provider.sessions[0].allow_cleanup.set()
            reader.close("held_original_owner_cleanup")
        except Exception as exc:
            errors.append(exc)

    def observe():
        reader.request_stop("external_stop")
        snapshots.append(reader.cleanup_complete)
        observed.set()

    thread = threading.Thread(target=owner)
    observer = threading.Thread(target=observe)
    thread.start()
    try:
        _wait(lambda: bool(provider.sessions))
        source = provider.sessions[0]
        assert source.close_entered.wait(1)
        observer.start()
        assert observed.wait(1), "cached status or stop waited for native cleanup"
        assert snapshots == [False] and reader._source_session is source
    finally:
        provider.sessions[0].release_close.set()
        thread.join(3)
        if observer.ident is not None:
            observer.join(3)
    assert not thread.is_alive() and not observer.is_alive() and not errors
    assert reader.cleanup_complete


def test_reader_stop_before_open_acquires_no_source():
    provider = _ControlledProvider()
    reader = _reader(provider)
    reader.request_stop("cancel_before_open")
    with pytest.raises(RuntimeError, match="stopped before open"):
        reader.open(_read_spec(reader))
    assert not provider.sessions and reader.cleanup_complete


@pytest.mark.parametrize("mode", ["pending", "error"])
def test_target_blocks_replacement_until_stop_retries_original_reader(tmp_path, mode):
    provider = _ControlledProvider(mode)
    controller, _registry, _source = _controller(
        tmp_path, source_provider=provider, source_kind=SourceKind.WINDOW
    )
    backend = controller._handle.control_client._backend
    controller.submit_action("start")
    try:
        state = _wait_terminal(controller)
        reader, worker = backend._reader, backend._worker
        source = provider.sessions[0]
        assert state.control_snapshot.state["state"] == "error"
        assert state.control_snapshot.state["cleanup_complete"] is False
        assert not backend.cleanup_complete and not state.control_snapshot.state["terminal_receipt"]
        assert reader._source_session is source and worker.is_alive()
        assert controller.action_availability()["start"][0] is False
        assert controller.action_availability()["stop"][0] is True
        with pytest.raises(RuntimeControlError):
            controller.submit_action("start")
        assert backend._reader is reader and backend._worker is worker
        assert len(provider.sessions) == 1
        source.allow_cleanup.set()
        controller.submit_action("stop")
        worker.join(3)
        assert not worker.is_alive()
        state = controller.refresh_state().control_snapshot.state
        assert state["state"] == "stopped" and state["cleanup_complete"] is True
        assert backend.cleanup_complete and reader.cleanup_complete
        assert all(thread is worker for thread in source.close_calls)
        assert controller.action_availability()["start"][0] is True
    finally:
        for source in provider.sessions:
            source.allow_cleanup.set()
        controller.close()


def test_failed_handle_close_retains_claim_and_inspection_until_detach_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(target_module, "_DETACH_TIMEOUT_SECONDS", 0.05)
    provider = _ControlledProvider("error")
    controller, _registry, _source = _controller(tmp_path, source_provider=provider)
    controller.submit_action("start")
    _wait_terminal(controller)
    handle = controller._handle
    backend = handle.control_client._backend
    reader, worker = backend._reader, backend._worker
    session_id = controller.state.session.session_id
    try:
        with pytest.raises(RuntimeControlError, match="detach deadline"):
            controller.close_active()
        assert controller._handle is handle and not handle._closed
        assert backend._reader is reader and backend._worker is worker and worker.is_alive()
        assert handle.inspection_port.snapshot(session_id).session_id == session_id
        assert controller.action_availability()["start"][0] is False
        provider.sessions[0].allow_cleanup.set()
        controller.close_active()
        assert controller._handle is None and handle._closed and backend.cleanup_complete
        assert not worker.is_alive()
    finally:
        provider.sessions[0].allow_cleanup.set()
        controller.close()


@pytest.mark.parametrize("action", ["stop", "detach"])
def test_request_during_failed_close_is_not_lost(tmp_path, action):
    provider = _ControlledProvider("error", hold_close=True, fail_first=True)

    class OpenThenFail:
        store_root = tmp_path

        def execute(self, *, reader, read_spec, **_kwargs):
            reader.open(read_spec)
            raise RuntimeError("original stream failure")

    controller, _registry, _source = _controller(
        tmp_path, source_provider=provider, run_service=OpenThenFail()
    )
    backend = controller._handle.control_client._backend
    controller.submit_action("start")
    detach_errors = []
    detach_thread = None

    def detach():
        try:
            controller.close_active()
        except Exception as exc:
            detach_errors.append(exc)

    try:
        _wait(lambda: bool(provider.sessions))
        source = provider.sessions[0]
        assert source.close_entered.wait(1)
        worker = backend._worker
        source.allow_cleanup.set()
        if action == "stop":
            controller.submit_action("stop")
            assert controller.refresh_state().control_snapshot.state["state"] == "stopping"
            assert not backend.cleanup_complete
        else:
            detach_thread = threading.Thread(target=detach)
            detach_thread.start()
            _wait(backend._cleanup_retry.is_set)
        source.release_close.set()
        worker.join(3)
        assert not worker.is_alive(), "request made during close was lost"
        assert source.close_calls == [worker, worker] and backend.cleanup_complete
        if detach_thread is not None:
            detach_thread.join(3)
            assert not detach_thread.is_alive() and not detach_errors
            assert controller._handle is None
        else:
            state = controller.refresh_state().control_snapshot.state
            assert state["state"] == "stopped" and "original stream failure" in state["error"]
    finally:
        for source in provider.sessions:
            source.allow_cleanup.set()
            source.release_close.set()
        controller.close()
        if detach_thread is not None:
            detach_thread.join(3)


def test_starting_observer_detach_cancels_unstarted_worker_reservation(tmp_path):
    provider = _SourceProvider()
    controller, _registry, _source = _controller(tmp_path, source_provider=provider)
    backend = controller._handle.control_client._backend
    session = controller.state.session
    errors = []

    def observer(event):
        if event.event_type == "state.changed" and backend.get_state(session).state["state"] == "starting":
            try:
                backend.detach(session)
            except Exception as exc:
                errors.append(exc)

    subscription = backend.subscribe(session, observer)
    command = ControlCommandEnvelope(
        uuid.uuid4().hex, uuid.uuid4().hex, session,
        target_module.TEMPORAL_STREAM_START, target_module.TEMPORAL_STREAM_CAPABILITY_VERSION,
        session.state_revision,
    )
    try:
        backend.submit(session, command)
        assert not errors and not provider.sessions and backend.cleanup_complete
        assert backend._session_id is None and backend._worker is None
    finally:
        subscription.close()
        controller.close()


def test_window_readiness_still_requires_source_provider_support(tmp_path):
    provider = _SourceProvider()
    provider.supported_kinds = lambda: (SourceKind.REGION,)
    target = target_module.TemporalStreamRuntimeTargetProvider(
        source_provider=provider, processor_registry=_Registry(),
        run_service=SimpleNamespace(store_root=tmp_path, execute=lambda **_kwargs: None),
        project_binding=TemporalProjectBinding("project:test", 1),
    )
    descriptor = target.descriptors(RuntimeCatalogContext(
        program_mode="general", source=_source_spec(SourceKind.WINDOW),
        target_configurations={target_module.TEMPORAL_STREAM_TARGET_ID: _configuration()},
    ))[0]
    assert SourceKind.WINDOW in descriptor.source_kinds
    assert not descriptor.ready and "does not support window" in descriptor.blocking_reason


def test_default_workbench_composition_uses_injected_window_provider_for_temporal(tmp_path):
    from runtime.workbench.composition import build_run_inspection_controller
    from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
    from screen_selector.cv.temporal.contracts import TemporalProjectBinding
    from screen_selector.cv.temporal.service import TemporalRunService

    provider = _SourceProvider(frame_count=1)
    controller = build_run_inspection_controller(
        program_mode="general", project_id="project:test", project_revision="revision:4",
        capture_source_provider=provider, temporal_processor_registry=_Registry(),
        temporal_run_service=TemporalRunService(TemporalRunStoreService(tmp_path)),
        temporal_project_binding=TemporalProjectBinding("project:test", 4),
        source=_source_spec(SourceKind.WINDOW),
    )
    try:
        controller.select_target(target_module.TEMPORAL_STREAM_TARGET_ID)
        controller.open_selected(configuration=_configuration())
        assert controller.state.active_descriptor.ready
        controller.submit_action("start")
        state = _wait_terminal(controller).control_snapshot.state
        assert state["state"] == "finished" and state["frames_published"] == 1
        assert state["cleanup_complete"] is True
        assert len(provider.sessions) == 1 and provider.sessions[0].cleanup_complete
        assert provider.sessions[0].spec.kind is SourceKind.WINDOW
    finally:
        controller.close()
