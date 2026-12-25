"""Streaming ownership proofs using bounded synthetic pipes, never an ML runtime."""
from __future__ import annotations

from dataclasses import replace
import json
import math
from pathlib import Path
import sys
import threading
import time

import pytest

from screph_process.linux_scope_contracts import (
    LinuxScopeTargetExitReceipt, LinuxScopeTargetIdentity, LinuxScopeTargetStatus,
)
from runtime.inspection import FrameReference
from runtime.ml.streaming_inference import session as session_module
from runtime.ml.streaming_inference.contracts import (
    ImageModelRuntimeConfig, ModelFramePrediction, StreamingInferenceCancelledError,
    StreamingInferenceSession, StreamingInferenceWorkerError,
)
from runtime.sources import SourceFrame


VERSION = session_module.STREAMING_INFERENCE_PROTOCOL_VERSION
IDENTITY = LinuxScopeTargetIdentity(777, 1234, "b" * 32)


def config():
    return ImageModelRuntimeConfig.from_document({
        "schema_version": "screph.image-model-runtime-config.v1",
        "artifact_root": "C:/exact/artifacts",
        "model_manifest_ref": "models/promoted/model-1/manifest.json",
        "model_manifest_digest": "sha256:" + "a" * 64,
        "device": "cpu", "confidence_threshold": .4,
    })


def frame():
    return SourceFrame(
        frame_ref=FrameReference(session_id="session", source_id="source", frame_id="source:1",
                                  sequence=1, coordinate_space_revision="space",
                                  captured_at_ns=123, media_timestamp_ns=456),
        width=2, height=2, stride=8, pixel_format="bgra8",
        pixels=bytes([1, 2, 3, 255] * 4), metadata={},
    )


class Transport:
    """One immutable target witness and independent synthetic guardian lifecycle."""

    def __init__(self, command, **options):
        self.command, self.options = command, options
        self.lock = threading.Lock()
        self.output = bytearray()
        self.documents = []
        self.started = False
        self.killed = False
        self.blocked_event = None
        self.ack_reason = None
        self.target_code = 0
        self.hold_cleanup = False
        self.fail_cleanup = False
        self.retry_count = 0
        self.unknown_after_kill = False
        self.containment_kind = "linux_scope"
        self.stopping = threading.Event()
        self.state = dict(
            running=True, thread_alive=True, error="", target_exit_code=None,
            guardian_exit_code=None, target_status=LinuxScopeTargetStatus(IDENTITY),
            cleanup=None,
        )

    def start(self):
        self.started = True

    def emit(self, event, **fields):
        fields.update(event=event, protocol_version=VERSION)
        with self.lock:
            self.output.extend(json.dumps(fields).encode() + b"\n")

    def prediction(self, document):
        prediction = ModelFramePrediction.from_document({
            "schema_version": "screph.model-frame-prediction.v1",
            "frame_ref": document["frame_ref"], "model_id": "model:exact",
            "model_manifest_digest": config().model_manifest_digest,
            "task_ref": "detection.axis_aligned_boxes.v1", "device": "cpu",
            "latency_ms": 1.0, "predictions": [], "metadata": {},
        })
        self.emit("prediction", prediction=prediction.to_document())

    def send(self, data):
        if data[:1] != b"{":
            event, document = "hello", None
        else:
            document = json.loads(data)
            event = document["event"]
            self.documents.append(document)
        self.stopping.set() if event == "stop" else None
        if self.blocked_event == event:
            return
        if event == "hello":
            self.emit("hello")
        elif event == "load":
            self.emit("ready", model_id="model:exact", task_ref="detection.axis_aligned_boxes.v1", device="cpu")
        elif event == "infer":
            self.prediction(document)
        elif event == "stop":
            self.emit("stopped", reason=self.ack_reason or document["reason"])
            self.exit_target(self.target_code)
            if not self.hold_cleanup:
                self.settle()

    def exit_target(self, code):
        receipt = (LinuxScopeTargetExitReceipt(IDENTITY, exit_code=code) if code >= 0
                   else LinuxScopeTargetExitReceipt(IDENTITY, termination_signal=-code))
        with self.lock:
            self.state["target_status"] = LinuxScopeTargetStatus(IDENTITY, receipt)
            self.state["target_exit_code"] = code

    def settle(self):
        with self.lock:
            self.state["thread_alive"] = False
            self.state["running"] = False
            self.state["guardian_exit_code"] = -9
            self.state["cleanup"] = {
                "complete": not self.fail_cleanup, "containment_kind": self.containment_kind,
                "errors": ("scope_cleanup:LinuxScopeError",) if self.fail_cleanup else (),
            }

    def kill(self):
        if self.killed:
            return
        self.killed = True
        self.state["stop_requested"] = True
        before = self.state["target_status"]
        self.state["target_observed_alive_before_stop"] = (before is not None and before.error_code is None
            and before.exit_receipt is None and before.identity == IDENTITY
            and self.state["target_exit_code"] is None)
        if self.state["target_exit_code"] is None:
            if self.unknown_after_kill:
                self.state["target_status"] = LinuxScopeTargetStatus(IDENTITY, error_code="target_status_unknown")
                self.state["target_status_unobservable_after_stop"] = (before.error_code is None
                    and before.exit_receipt is None and before.identity == IDENTITY)
            else:
                self.exit_target(-9)
        self.settle()

    def drain(self):
        with self.lock:
            result = bytes(self.output)
            self.output.clear()
            return result, 0

    def snapshot(self):
        with self.lock:
            return dict(self.state)

    def retry_cleanup(self, *, timeout):
        assert timeout > 0
        self.retry_count += 1
        self.settle()
        return not self.fail_cleanup

    def stderr_text(self):
        return "bounded synthetic diagnostic"


@pytest.fixture
def case(monkeypatch):
    created = []

    def factory(command, **options):
        transport = Transport(command, **options)
        created.append(transport)
        return transport

    monkeypatch.setattr(session_module, "current_platform", lambda: "linux")
    owner = session_module.PersistentStreamingInferenceSession(
        config(), frame_capacity=16, python_executable=sys.executable,
        startup_timeout=.4, inference_timeout=.4, close_timeout=.5,
        transport_factory=factory,
    )
    yield owner, created
    if not owner.cleanup_complete:
        if created:
            created[0].fail_cleanup = False
            created[0].hold_cleanup = False
            created[0].kill()
        try:
            owner.close("owner_close")
        except StreamingInferenceWorkerError:
            pass
        assert owner.cleanup_complete


def background(call):
    results = []

    def run():
        try:
            results.append(call())
        except Exception as exc:
            results.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    return thread, results


def eventually(predicate, timeout=1):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "synthetic condition did not finish"
        time.sleep(.002)


def test_constructor_is_inert_and_current_protocol_is_explicit(case, monkeypatch):
    owner, created = case
    monkeypatch.setattr(session_module.tempfile, "TemporaryDirectory", lambda **kw: pytest.fail("constructor acquired temp"))
    assert not created and owner._buffer is None and owner._temporary is None
    assert isinstance(owner, StreamingInferenceSession)
    assert owner.cleanup_complete is False and owner.terminal_receipt is False


def test_open_uses_selected_python_environment_and_process_tree(case):
    owner, created = case
    owner.open()
    transport = created[0]
    assert transport.command[0] == str(Path(sys.executable).resolve())
    assert transport.command[1:3] == ("-m", "runtime.ml.streaming_inference.worker")
    assert transport.options["containment"] == "process_tree"
    assert transport.options["env"]["PYTHONUNBUFFERED"] == "1"
    assert transport.options["max_stderr_bytes"] == 64 * 1024
    assert owner.model_id == "model:exact" and owner.device == "cpu"
    assert owner.infer(frame()).frame_ref == frame().frame_ref
    owner.close("finished")
    assert owner.cleanup_complete is True and owner.terminal_receipt is True
    assert transport.state["target_exit_code"] == 0 and transport.state["guardian_exit_code"] == -9


@pytest.mark.parametrize("reason", [None, True, 1, "", " stop", "STOP", "user-stop", "x" * 65, "стоп"])
def test_invalid_reason_never_mutates_cancellation(case, reason):
    owner, _ = case
    with pytest.raises(ValueError):
        owner.request_stop(reason)
    assert not owner.cancelled


@pytest.mark.parametrize("value", [True, 0, -1, math.inf, math.nan])
def test_nonfinite_timeouts_are_rejected_before_owner_acquisition(value):
    with pytest.raises(ValueError):
        session_module.PersistentStreamingInferenceSession(
            config(), frame_capacity=16, python_executable=sys.executable, startup_timeout=value)


def test_stop_before_open_acquires_nothing(case):
    owner, created = case
    owner.request_stop("user_stop")
    with pytest.raises(StreamingInferenceCancelledError):
        owner.open()
    owner.close("stopped")
    assert not created and owner.cleanup_complete is True and not owner.terminal_receipt


@pytest.mark.parametrize("phase", ["hello", "load", "infer"])
def test_stop_interrupts_command_wait_without_waiting_for_command_lock(case, phase):
    owner, created = case
    if phase == "infer":
        owner.open()
        transport = created[0]
        transport.blocked_event = phase
        call = lambda: owner.infer(frame())
    else:
        original = owner._transport_factory

        def blocked_factory(*args, **kwargs):
            transport = original(*args, **kwargs)
            transport.blocked_event = phase
            return transport

        owner._transport_factory = blocked_factory
        call = owner.open
    thread, results = background(call)
    eventually(lambda: created and created[0].started)
    if phase in {"load", "infer"}:
        eventually(lambda: any(item["event"] == phase for item in created[0].documents))
    began = time.monotonic()
    owner.request_stop("user_stop")
    assert time.monotonic() - began < .05
    thread.join(.25)
    assert not thread.is_alive()
    assert isinstance(results[0], StreamingInferenceCancelledError)
    owner.close("stopped")
    assert owner.cleanup_complete is True and not owner.terminal_receipt and not owner.error_code


def test_late_prediction_after_cancel_is_discarded(case):
    owner, created = case
    owner.open()
    transport = created[0]
    transport.blocked_event = "infer"
    thread, result = background(lambda: owner.infer(frame()))
    eventually(lambda: any(item["event"] == "infer" for item in transport.documents))
    owner.request_stop("user_stop")
    thread.join(.25)
    transport.prediction(transport.documents[-1])
    owner.close("stopped")
    assert isinstance(result[0], StreamingInferenceCancelledError)
    assert owner.cleanup_complete is True and owner.error_code == ""
    assert transport.output == b""


@pytest.mark.parametrize("changed", [{}, {"device": "cuda"}, {"device": 1}, {"model_id": ""},
                                    {"model_id": False}, {"task_ref": ""}, {"task_ref": ["task"]}])
def test_late_ready_obeys_the_normal_identity_contract(case, changed):
    owner, created = case
    original = owner._transport_factory

    def blocked_factory(*args, **kwargs):
        transport = original(*args, **kwargs)
        transport.blocked_event = "load"
        return transport

    owner._transport_factory = blocked_factory
    thread, result = background(owner.open)
    eventually(lambda: created and any(item["event"] == "load" for item in created[0].documents))
    owner.request_stop("user_stop")
    thread.join(.25)
    assert isinstance(result[0], StreamingInferenceCancelledError)
    fields = {"model_id": "model:exact", "task_ref": "detection.axis_aligned_boxes.v1", "device": "cpu"}
    fields.update(changed)
    created[0].emit("ready", **fields)
    if changed:
        with pytest.raises(StreamingInferenceWorkerError) as error:
            owner.close("stopped")
        assert error.value.code == "streaming_protocol_error"
    else:
        owner.close("stopped")
        assert not owner.error_code
    assert owner.cleanup_complete and not owner.terminal_receipt


@pytest.mark.parametrize("payload", [b"{broken}\n", b"{}\n{}\n", b"[" * 2000 + b"]" * 2000 + b"\n"])
def test_protocol_failure_survives_explicit_cancellation(case, payload):
    owner, created = case
    owner.open()
    transport = created[0]
    transport.blocked_event = "infer"
    thread, result = background(lambda: owner.infer(frame()))
    eventually(lambda: any(item["event"] == "infer" for item in transport.documents))
    owner.request_stop("user_stop")
    thread.join(.25)
    transport.output.extend(payload)
    with pytest.raises(StreamingInferenceWorkerError) as error:
        owner.close("stopped")
    assert error.value.code == "streaming_protocol_error"
    assert owner.cleanup_complete is True and not owner.terminal_receipt


def test_late_worker_error_is_not_hidden_by_stop(case):
    owner, created = case
    owner.open()
    transport = created[0]
    transport.blocked_event = "infer"
    thread, _result = background(lambda: owner.infer(frame()))
    eventually(lambda: any(item["event"] == "infer" for item in transport.documents))
    owner.request_stop("user_stop")
    thread.join(.25)
    transport.emit("error", error_type="BackendFailure", message="failed", terminal=True)
    with pytest.raises(StreamingInferenceWorkerError) as error:
        owner.close("stopped")
    assert error.value.code == "streaming_worker_failed" and owner.cleanup_complete


@pytest.mark.parametrize("partial", [b"", b'{"event":"prediction"'])
def test_own_scope_kill_can_complete_cancel_without_observable_target_exit(case, partial):
    owner, created = case
    owner.open()
    transport = created[0]
    transport.blocked_event = "infer"
    transport.unknown_after_kill = True
    thread, result = background(lambda: owner.infer(frame()))
    eventually(lambda: any(item["event"] == "infer" for item in transport.documents))
    owner.request_stop("user_stop")
    thread.join(.25)
    transport.output.extend(partial)
    owner.close("stopped")
    assert isinstance(result[0], StreamingInferenceCancelledError)
    assert owner.cleanup_complete and not owner.terminal_receipt and not owner.error_code
    assert transport.state["target_exit_code"] is None
    assert transport.state["target_status"].error_code == "target_status_unknown"


@pytest.mark.parametrize("preexisting", [False, True])
def test_partial_reply_with_negative_exit_requires_pre_stop_alive_observation(case, preexisting):
    owner, created = case
    owner.open()
    transport = created[0]
    transport.blocked_event = "infer"
    thread, result = background(lambda: owner.infer(frame()))
    eventually(lambda: any(item["event"] == "infer" for item in transport.documents))
    owner.request_stop("user_stop")
    thread.join(.25)
    assert isinstance(result[0], StreamingInferenceCancelledError)
    if preexisting:
        transport.exit_target(-9)
    transport.output.extend(b'{"event":"prediction"')
    if preexisting:
        with pytest.raises(StreamingInferenceWorkerError) as error:
            owner.close("stopped")
        assert error.value.code == "streaming_protocol_error"
    else:
        owner.close("stopped")
        assert not owner.error_code
    assert owner.cleanup_complete and not owner.terminal_receipt


@pytest.mark.parametrize("confirmed,payload", [(False, b'{"event":"prediction"'),
                                               (True, b'{"event":"prediction"'),
                                               (True, b'{broken}\n')])
def test_windows_partial_reply_needs_confirmed_own_job_termination(case, confirmed, payload):
    owner, created = case
    owner.open()
    transport = created[0]
    transport.blocked_event = "infer"
    thread, result = background(lambda: owner.infer(frame()))
    eventually(lambda: any(item["event"] == "infer" for item in transport.documents))
    owner.request_stop("user_stop")
    thread.join(.25)
    assert isinstance(result[0], StreamingInferenceCancelledError)
    transport.containment_kind = "windows_job"
    transport.state.update(target_status=None, target_exit_code=1, windows_forced_stop_confirmed=confirmed)
    transport.output.extend(payload)
    if confirmed and b"\n" not in payload:
        owner.close("stopped")
        assert not owner.error_code
    else:
        with pytest.raises(StreamingInferenceWorkerError) as error:
            owner.close("stopped")
        assert error.value.code == "streaming_protocol_error"
    assert owner.cleanup_complete and not owner.terminal_receipt


@pytest.mark.parametrize("prior_error", ["target_status_unknown", "target_status_protocol_error",
                                        "target_status_transport_failed", "target_status_drain_incomplete"])
def test_preexisting_target_failure_is_never_softened_by_own_stop(case, prior_error):
    owner, created = case
    owner.open()
    transport = created[0]
    transport.blocked_event = "infer"
    transport.unknown_after_kill = True
    thread, _result = background(lambda: owner.infer(frame()))
    eventually(lambda: any(item["event"] == "infer" for item in transport.documents))
    owner.request_stop("user_stop")
    thread.join(.25)
    transport.state["target_status"] = LinuxScopeTargetStatus(IDENTITY, error_code=prior_error)
    with pytest.raises(StreamingInferenceWorkerError) as error:
        owner.close("stopped")
    assert error.value.code == "streaming_target_status_error" and owner.cleanup_complete
    assert transport.state["target_status_unobservable_after_stop"] is False


@pytest.mark.parametrize("cancelled", [False, True])
def test_boolean_protocol_version_is_rejected_in_normal_and_late_decoder(case, cancelled):
    owner, created = case
    owner.open()
    transport = created[0]
    transport.blocked_event = "infer"
    thread, result = background(lambda: owner.infer(frame()))
    eventually(lambda: any(item["event"] == "infer" for item in transport.documents))
    if cancelled:
        owner.request_stop("user_stop")
        thread.join(.25)
    transport.output.extend(json.dumps({"event": "prediction", "protocol_version": True, "prediction": {}}).encode() + b"\n")
    if cancelled:
        with pytest.raises(StreamingInferenceWorkerError) as error:
            owner.close("stopped")
        assert error.value.code == "streaming_protocol_error"
    else:
        thread.join(.25)
        assert isinstance(result[0], StreamingInferenceWorkerError)
        assert result[0].code == "streaming_protocol_error"


def test_exact_stop_reason_and_target_exit_are_required(case):
    owner, created = case
    owner.open()
    created[0].ack_reason = "another_reason"
    with pytest.raises(StreamingInferenceWorkerError) as error:
        owner.close("finished")
    assert error.value.code == "streaming_protocol_error"
    assert owner.cleanup_complete and not owner.terminal_receipt


def test_guardian_exit_zero_cannot_replace_target_exit(case):
    owner, created = case
    owner.open()
    created[0].target_code = 7
    with pytest.raises(StreamingInferenceWorkerError) as error:
        owner.close("finished")
    assert error.value.code == "streaming_target_exited"
    assert owner.cleanup_complete and not owner.terminal_receipt


def test_stop_ack_does_not_publish_receipt_or_release_mmap_before_cleanup(case):
    owner, created = case
    owner.open()
    transport = created[0]
    transport.hold_cleanup = True
    thread, result = background(lambda: owner.close("finished"))
    assert transport.stopping.wait(.2)
    assert owner.cleanup_complete is False and owner.terminal_receipt is False
    assert owner._buffer is not None and not owner._buffer.closed
    transport.settle()
    thread.join(.3)
    assert result == [None] and owner.cleanup_complete and owner.terminal_receipt


def test_cleanup_receipt_without_transport_thread_exit_cannot_release_mmap(case):
    owner, created = case
    owner.open()
    transport = created[0]
    transport.hold_cleanup = True
    thread, result = background(lambda: owner.close("finished"))
    assert transport.stopping.wait(.2)
    with transport.lock:
        transport.state["cleanup"] = {"complete": True, "containment_kind": "linux_scope"}
    time.sleep(.03)
    assert not owner.cleanup_complete and owner._buffer is not None
    transport.settle()
    thread.join(.3)
    assert result == [None] and owner.cleanup_complete


def test_incomplete_cleanup_retains_same_owner_and_requires_explicit_retry(case):
    owner, created = case
    owner.open()
    transport = created[0]
    transport.fail_cleanup = True
    with pytest.raises(StreamingInferenceWorkerError) as error:
        owner.close("finished")
    assert error.value.code == "streaming_cleanup_incomplete"
    assert not owner.cleanup_complete and not owner.terminal_receipt
    assert owner._transport is transport and owner._buffer is not None
    assert transport.retry_count == 0
    transport.fail_cleanup = False
    owner.close("finished")
    assert transport.retry_count == 1 and len(created) == 1
    assert owner.cleanup_complete and owner.terminal_receipt


def test_exported_mmap_lease_blocks_cleanup_and_can_be_released(case):
    owner, _ = case
    owner.open()
    exported = memoryview(owner._buffer)
    try:
        with pytest.raises(StreamingInferenceWorkerError) as error:
            owner.close("finished")
        assert error.value.code == "streaming_buffer_release_failed"
        assert not owner.cleanup_complete and not owner.terminal_receipt
        assert owner._buffer_file is not None and owner._temporary is not None
    finally:
        exported.release()
    owner.close("finished")
    assert owner.cleanup_complete and owner.terminal_receipt


def test_target_status_failure_is_preserved_after_tree_cleanup(case):
    owner, created = case
    owner.open()
    transport = created[0]
    owner.request_stop("user_stop")
    transport.state["target_status"] = LinuxScopeTargetStatus(IDENTITY, error_code="target_status_unknown")
    with pytest.raises(StreamingInferenceWorkerError) as error:
        owner.close("stopped")
    assert error.value.code == "streaming_target_status_error"
    assert owner.cleanup_complete and not owner.terminal_receipt


def test_different_receipt_identity_is_never_accepted_as_target_exit(case):
    owner, created = case
    owner.open()
    transport = created[0]
    receipt = LinuxScopeTargetExitReceipt(replace(IDENTITY, start_ticks=9999), exit_code=0)
    transport.state.update(target_exit_code=0, target_status=LinuxScopeTargetStatus(IDENTITY, receipt))
    with pytest.raises(StreamingInferenceWorkerError) as error:
        owner.infer(frame())
    assert error.value.code == "streaming_target_status_error"


def test_response_flood_is_bounded_before_prediction_publication(case, monkeypatch):
    owner, created = case
    owner.open()
    transport = created[0]
    monkeypatch.setattr(session_module, "MAX_WORKER_RESPONSE_BYTES", 128)
    transport.output.extend(b"x" * 129)
    with pytest.raises(StreamingInferenceWorkerError) as error:
        owner.infer(frame())
    assert error.value.code == "streaming_protocol_error"
    assert len(owner._stdout) <= 128


def test_command_timeout_stops_transport_without_pipe_write_or_queue_wait(case):
    owner, created = case
    owner.open()
    created[0].blocked_event = "infer"
    owner._inference_timeout = .03
    with pytest.raises(StreamingInferenceWorkerError) as error:
        owner.infer(frame())
    assert error.value.code == "streaming_response_timeout" and created[0].killed


def test_unsupported_platform_fails_before_temp_or_process(case, monkeypatch):
    owner, created = case
    monkeypatch.setattr(session_module, "current_platform", lambda: "darwin")
    with pytest.raises(StreamingInferenceWorkerError) as error:
        owner.open()
    assert error.value.code == "streaming_unsupported_platform"
    assert not created and owner._temporary is None


def test_repeated_close_after_complete_does_not_resend_or_replace_owner(case):
    owner, created = case
    owner.open()
    owner.close("finished")
    documents = list(created[0].documents)
    owner.close("finished")
    assert len(created) == 1 and created[0].documents == documents
    with pytest.raises(StreamingInferenceWorkerError):
        owner.open()


@pytest.mark.parametrize("condition", ["still_active", "query_failed"])
def test_windows_tree_keeps_original_job_until_zero_active_processes(condition):
    from types import SimpleNamespace
    from screph_process.pipe_transport_windows import WindowsPipeProcessOwner

    errors = []
    active = [True]
    calls = []

    class Job:
        def terminate(self, code):
            calls.append("terminate")

        def is_empty(self):
            calls.append("query")
            if condition == "query_failed" and active[0]:
                raise OSError("query failed")
            return not active[0]

        def close(self):
            calls.append("close")

    job = Job()
    owner = WindowsPipeProcessOwner(lambda stage, exc: errors.append(stage), process_tree=True)
    owner.job = job
    owner.process = SimpleNamespace(wait=lambda timeout: 0)
    owner.contained = True
    owner.signal_stop()
    assert owner.finish_process(timeout=.01) == (True, 0)
    owner.close_containment()
    assert owner.job is job and owner.released is False and "close" not in calls
    assert errors == ["job_empty"]
    active[0] = False
    owner.prepare_retry()
    assert owner.finish_process(timeout=.1) == (True, 0)
    owner.close_containment()
    assert owner.released is True and owner.job is None
    assert calls.count("terminate") == 1 and calls.count("close") == 1


def test_windows_tree_explicit_retry_can_kill_same_unassigned_root_after_transient_failure():
    from types import SimpleNamespace
    from screph_process.pipe_transport_windows import WindowsPipeProcessOwner

    errors = []
    attempts = []
    exited = [False]

    def kill():
        attempts.append("kill")
        if len(attempts) == 1:
            raise OSError("transient kill failure")
        exited[0] = True

    def wait(timeout):
        if not exited[0]:
            raise TimeoutError("root is still suspended")
        return 1

    job = SimpleNamespace(terminate=lambda code: None, is_empty=lambda: True, close=lambda: None)
    process = SimpleNamespace(kill=kill, wait=wait)
    owner = WindowsPipeProcessOwner(lambda stage, exc: errors.append(stage), process_tree=True)
    owner.process, owner.job = process, job
    owner.signal_stop()
    assert owner.finish_process(timeout=.01) == (False, None)
    owner.close_containment()
    assert owner.process is process and owner.job is job and not owner.released
    owner.prepare_retry()
    owner.signal_stop()
    assert owner.finish_process(timeout=.1) == (True, 1)
    owner.close_containment()
    assert owner.released and attempts == ["kill", "kill"]


@pytest.mark.parametrize("already_exited,forced,termination_fails", [(False, True, False),
                                                                   (True, True, False),
                                                                   (False, False, False),
                                                                   (False, True, True)])
def test_windows_forced_stop_witness_uses_original_live_handle(already_exited, forced, termination_fails):
    from types import SimpleNamespace
    from screph_process.pipe_transport import BoundedProcessTransport
    from screph_process.pipe_transport_windows import WindowsPipeProcessOwner

    calls, errors = [], []

    def poll():
        calls.append("poll")
        return 1 if already_exited else None

    def terminate(code):
        calls.append(("terminate", code))
        if termination_fails:
            raise OSError("termination failed")

    process = SimpleNamespace(poll=poll, kill=lambda: calls.append("kill"))
    job = SimpleNamespace(terminate=terminate)
    owner = WindowsPipeProcessOwner(lambda stage, exc: errors.append(stage), process_tree=True)
    owner.process, owner.job, owner.contained = process, job, True
    owner.prepare_stop(forced)
    owner.signal_stop()
    expected = forced and not already_exited and not termination_fails
    assert owner.windows_forced_stop_confirmed is expected
    assert calls.index("poll") < calls.index(("terminate", 1)) if forced else "poll" not in calls
    # The transport exposes the cached native fact; snapshot does not poll.
    transport = BoundedProcessTransport(("selected-python",), containment="process_tree",
                                        max_command_bytes=64, max_stdout_bytes=64)
    transport._capture_target_status(owner)
    before = list(calls)
    assert transport.snapshot()["windows_forced_stop_confirmed"] is expected
    assert calls == before
    assert owner.process is process and owner.job is job


def test_windows_failed_termination_does_not_reuse_an_old_alive_witness():
    from types import SimpleNamespace
    from screph_process.pipe_transport_windows import WindowsPipeProcessOwner

    attempts, errors, code = [], [], [None]

    def terminate(exit_code):
        attempts.append(exit_code)
        if len(attempts) == 1:
            raise OSError("termination failed once")

    process = SimpleNamespace(poll=lambda: code[0], kill=lambda: None)
    job = SimpleNamespace(terminate=terminate)
    owner = WindowsPipeProcessOwner(lambda stage, exc: errors.append(stage), process_tree=True)
    owner.process, owner.job, owner.contained = process, job, True
    owner.interrupt()
    assert not owner.windows_forced_stop_confirmed
    code[0] = 1  # Target exited before the explicitly requested retry.
    owner.prepare_retry()
    owner.prepare_stop(True)
    owner.signal_stop()
    assert owner._terminated and not owner.windows_forced_stop_confirmed
    assert attempts == [1, 1] and errors == ["job_terminate"]
