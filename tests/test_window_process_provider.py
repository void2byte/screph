"""Contained parent protocol tests; no native display, Qt or account activity."""
from __future__ import annotations

from collections import deque
from copy import deepcopy
import json
from pathlib import Path
import struct
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from screph_capture.live_protocol import encode_message
from screph_capture.shared_frame import SharedFrameWriter
from screph_capture import window_process_provider as provider
from screph_capture.x11_window_provider import X11WindowProvider
from screph_capture.win32_window_provider import Win32WindowProvider
from screph_capture import window_worker_protocol as wire
from screph_capture.contracts import (
    CaptureBackendUnavailableError, CaptureFramePendingError, CaptureTargetUnavailableError,
)
from screph_capture.window_contracts import WindowFrame, WindowInfo
from screph_capture.window_target import WindowReference


@pytest.fixture(params=(wire.X11_PROTOCOL, wire.WIN32_PROTOCOL), ids=("x11", "win32"))
def protocol(request):
    return request.param


def provider_type(protocol):
    return {"x11": X11WindowProvider, "win32": Win32WindowProvider}[protocol.provider]


def window(protocol, authority, native_id=7, *, width=2, height=1):
    return {"reference": {"provider": protocol.provider, "authority": authority,
                          "token": f"{native_id:032x}", "native_id": native_id},
            "process_id": 15, "title": "Fixture", "class_name": "Test",
            "mapped": True, "minimized": False,
            "rect": {"left": -12, "top": 6, "width": width, "height": height},
            "geometry_revision": 2}


def frame(info):
    width, height = info["rect"]["width"], info["rect"]["height"]
    return {"window": deepcopy(info), "sequence": 1, "captured_at_ns": 15,
            "width": width, "height": height, "stride": width * 4, "pixel_format": "bgra8"}


class FakeTransport:
    def __init__(self, protocol, command, *, max_command_bytes, max_stdout_bytes, cwd,
                 authority="a" * 32, handler=None,
                 partial=0, contained=True, complete=True, start_failure=False):
        assert max_command_bytes == wire.MAX_WINDOW_COMMAND_BYTES
        assert max_stdout_bytes == 128 * 1024 * 1024 + 4096 + 4
        assert cwd == str(Path(__file__).resolve().parents[1])
        self.protocol = protocol
        self.command, self.authority, self.handler = tuple(command), authority, handler
        self.partial, self.contained, self.complete = partial, contained, complete
        self.start_failure = start_failure
        self.running = False
        self.cleanup = None
        self.calls = []
        self.killed = 0
        self.started = 0
        self.chunks = deque()
        self.killed_event = threading.Event()
        self.frames = SharedFrameWriter() if protocol.shared_frames else None
        self.output_waits = 0

    def start(self):
        self.started += 1
        self.running = True
        if self.start_failure:
            raise RuntimeError("private native startup details")

    def snapshot(self):
        return {"contained": self.contained, "running": self.running,
                "error": "", "exit_code": None if self.running else -1,
                "thread_alive": self.running, "cleanup": self.cleanup}

    def drain(self):
        return (self.chunks.popleft() if self.chunks else b""), 0

    def wait_output(self, timeout):
        self.output_waits += 1
        if self.chunks:
            return True
        time.sleep(min(timeout, .001))
        return bool(self.chunks)

    def respond(self, command, kind="reply", *, pixels=b"", **values):
        if kind == "frame" and self.frames is not None:
            # This protocol announces pixels held in the worker's shared block.
            kind, values = "shared_frame", {**values, "shared": self.frames.descriptor(self.frames.store(pixels))}
            pixels = b""
        header = {"kind": kind, "op": command["op"], "request_id": command["request_id"],
                  "generation": command["generation"], **values}
        self.queue(encode_message(header, pixels, max_frame_bytes=provider.MAX_WINDOW_FRAME_BYTES))

    def queue(self, packet):
        if self.partial:
            self.chunks.extend(packet[start:start + self.partial]
                               for start in range(0, len(packet), self.partial))
        else:
            self.chunks.append(packet)

    def send(self, packet):
        assert self.contained is True and self.running is True
        command = json.loads(packet)
        self.calls.append(command)
        if self.handler is not None and self.handler(self, command):
            return
        info = window(self.protocol, self.authority)
        operation = command["op"]
        if operation == "open":
            self.respond(command, result={"authority": self.authority})
        elif operation == "enumerate":
            self.respond(command, "row", window=info)
            self.respond(command, result={"count": 1})
        elif operation in {"resolve", "foreground"}:
            self.respond(command, result=info)
        elif operation == "capture":
            self.respond(command, "frame", frame=frame(info), pixels=b"\x00\x00\x00\xff" * 2)
        elif operation == "suspend_capture":
            self.respond(command, result=None)
        else:
            raise AssertionError(operation)

    def kill(self):
        if self.killed:
            return
        self.killed += 1
        self.running = False
        self.cleanup = {"complete": self.complete}
        self.killed_event.set()


def case(protocol, *, output_format="bgra8", **options):
    transports = []
    def factory(command, **limits):
        transport = FakeTransport(protocol, command, **limits, **options)
        transports.append(transport)
        return transport
    host = provider_type(protocol)(transport_factory=factory, output_format=output_format,
                                   command_factory=lambda: ["private-fixture-worker"])
    return SimpleNamespace(host=host, transports=transports)


def code(call, expected):
    with pytest.raises(provider.WindowProcessProviderError) as failure:
        call()
    assert failure.value.code == expected and str(failure.value) == expected


def test_project_shared_rows_to_bgr_before_the_worker_reuses_the_block(protocol, monkeypatch):
    from screph_capture import bgr

    def send(transport, command):
        if command["op"] != "capture":
            return False
        sequence = len(views) + 1
        meta = frame(window(protocol, transport.authority, height=2))
        meta.update(sequence=sequence, captured_at_ns=50 + sequence, stride=11)
        row = bytes([sequence, 12, 13, 0, 21, 22, 23, 127, 88, 88, 88])
        transport.respond(command, "frame", frame=meta, pixels=row * 2)
        return True

    fixture = case(protocol, handler=send, output_format="bgr8")
    host = fixture.host
    views = []
    original = bgr.packed_bgr

    def checked(data, *args, **kwargs):
        assert isinstance(data, memoryview)
        # Borrow the actual parent mapping, never a private BGRA snapshot.
        assert data.obj is host._frames._block.buf.obj
        views.append(data)
        return original(data, *args, **kwargs)

    monkeypatch.setattr(bgr, "packed_bgr", checked)
    try:
        host.open()
        ref = host.enumerate_windows()[0].reference
        first = host.capture(ref, after_ns=50).packet
        second = host.capture(ref, after_ns=51).packet
        assert first.pixel_format == second.pixel_format == "bgr8"
        assert first.stride == second.stride == 6 and len(views) == 2
        assert (first.sequence, second.sequence, first.captured_at_ns, second.captured_at_ns) == (1, 2, 51, 52)
        for data in views:
            with pytest.raises(ValueError):
                len(data)  # Mapping export was released before the next request.
    finally:
        assert host.close()
    assert first.pixels == bytes([1, 12, 13, 21, 22, 23]) * 2
    assert second.pixels == bytes([2, 12, 13, 21, 22, 23]) * 2


@pytest.mark.parametrize("change", [{"pixel_format": "bgr8", "stride": 6}, {"stride": 7},
                                    {"captured_at_ns": 10}, {"height": 2}])
def test_bad_native_header_is_rejected_before_projection(protocol, change, monkeypatch):
    def send(transport, command):
        if command["op"] != "capture":
            return False
        meta = dict(frame(window(protocol, transport.authority)), **change)
        transport.respond(command, "frame", frame=meta, pixels=bytes(meta["stride"]))
        return True

    host = case(protocol, handler=send, output_format="bgr8").host
    monkeypatch.setattr(host._frames, "read", lambda *a, **k: pytest.fail("unvalidated pixel access"))
    try:
        host.open()
        ref = host.enumerate_windows()[0].reference
        code(lambda: host.capture(ref, after_ns=10), protocol.code("protocol_failed"))
    finally:
        assert host.close()


def test_requested_frame_boundary_crosses_the_wire_and_stale_worker_result_is_rejected(protocol):
    fixture = case(protocol)
    host = fixture.host
    try:
        host.open()
        reference = host.enumerate_windows()[0].reference
        assert host.capture(reference, after_ns=14).packet.captured_at_ns == 15
        assert fixture.transports[0].calls[-1]["after_ns"] == 14
        code(lambda: host.capture(reference, after_ns=15), protocol.code("protocol_failed"))
    finally:
        assert host.close()


def test_source_and_compiled_commands_use_owned_worker_module(protocol, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert provider.worker_command(protocol) == [sys.executable, "-u", "-m", protocol.worker_module]
    assert protocol.worker_module.startswith("screph_capture.")
    # The worker imports the library from its own root, whatever the caller's cwd.
    assert provider.library_root() == Path(provider.__file__).resolve().parents[1]
    assert (provider.library_root() / "screph_capture" / "__init__.py").is_file()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert provider.worker_command(protocol) == [sys.executable, protocol.entry_flag]


def test_constructor_is_inert_and_partial_messages_return_typed_owned_values(protocol):
    owned = case(protocol, partial=37)
    assert owned.transports == [] and owned.host.authority is None
    windows = owned.host.enumerate_windows(timeout=2)
    assert isinstance(windows[0], WindowInfo)
    assert owned.host.foreground_window(timeout=2) == windows[0]
    assert owned.host.resolve(windows[0].reference, timeout=2) == windows[0]
    captured = owned.host.capture(windows[0].reference, cursor_capture=True, timeout=2)
    assert isinstance(captured, WindowFrame) and captured.window.rect.left == -12
    assert captured.window.geometry_revision == 2 and captured.packet.pixels.endswith(b"\xff")
    transport = owned.transports[0]
    assert [item["op"] for item in transport.calls] == ["open", "enumerate", "foreground", "resolve", "capture"]
    assert transport.calls[-1]["cursor_capture"] is True
    assert owned.host.close() is True and owned.host.snapshot()["transport_retained"] is False


def test_no_command_is_sent_before_containment_and_timeout_retains_failed_owner(protocol):
    owned = case(protocol, contained=False, complete=False)
    code(lambda: owned.host.open(timeout=.03), protocol.code("timeout"))
    assert owned.transports[0].calls == [] and owned.transports[0].killed == 1
    assert owned.host.authority is None and owned.host.close(timeout=.02) is False
    assert owned.host.snapshot()["transport_retained"] is True


@pytest.mark.parametrize("field,value", [("request_id", 77), ("request_id", True),
    ("generation", "f" * 32), ("op", "capture"), ("kind", "unexpected")])
def test_wrong_ack_or_foreign_reply_is_terminal(protocol, field, value):
    def handler(transport, command):
        header = {"kind": "reply", **command, "result": {"authority": transport.authority}}
        header[field] = value
        transport.queue(encode_message(header))
        return True
    owned = case(protocol, handler=handler, complete=False)
    code(lambda: owned.host.open(), protocol.code("protocol_failed"))
    assert owned.transports[0].killed == 1 and owned.host.authority is None
    assert owned.host.snapshot()["transport_retained"] is True


@pytest.mark.parametrize("payload", [
    b"\x00\x00\x10\x01", b"\x00\x00\x00\x02[]",
    struct.pack("!I", 5) + b"{bad}",
])
def test_malformed_or_oversized_binary_header_is_terminal(protocol, payload):
    owned = case(protocol, handler=lambda transport, command: transport.queue(payload) or True)
    code(lambda: owned.host.open(), protocol.code("protocol_failed"))
    assert owned.transports[0].killed == 1


def test_partial_message_without_completion_uses_original_deadline(protocol):
    owned = case(protocol, handler=lambda transport, command: transport.queue(b"\x00\x00") or True, complete=False)
    started = time.monotonic()
    code(lambda: owned.host.open(timeout=.04), protocol.code("timeout"))
    assert time.monotonic() - started < .5 and owned.transports[0].killed == 1


def test_endless_rows_have_a_count_bound_and_never_return_a_partial_list(protocol, monkeypatch):
    monkeypatch.setattr(provider, "MAX_WINDOW_ROWS", 2)
    def handler(transport, command):
        if command["op"] == "enumerate":
            for native_id in range(1, 5):
                transport.respond(command, "row", window=window(protocol, transport.authority, native_id))
            return True
        return False
    owned = case(protocol, handler=handler)
    code(lambda: owned.host.enumerate_windows(), protocol.code("protocol_failed"))
    assert owned.transports[0].killed == 1


def test_missing_final_enumeration_reply_never_accepts_accumulated_rows(protocol):
    def handler(transport, command):
        if command["op"] == "enumerate":
            transport.respond(command, "row", window=window(protocol, transport.authority))
            return True
        return False
    owned = case(protocol, handler=handler)
    owned.host.open()
    code(lambda: owned.host.enumerate_windows(timeout=.04), protocol.code("timeout"))
    assert owned.transports[0].killed == 1


def test_no_response_and_cancellation_kill_worker_without_waiting_for_cleanup(protocol):
    cancelled = threading.Event()
    owned = case(protocol, handler=lambda transport, command: cancelled.set() or True, complete=False)
    started = time.monotonic()
    code(lambda: owned.host.open(timeout=1, cancelled=cancelled.is_set), protocol.code("cancelled"))
    assert time.monotonic() - started < .5 and owned.host.close(timeout=.01) is False
    assert owned.host.authority is None and owned.transports[0].killed == 1


def test_pre_cancel_and_zero_timeout_never_create_transport(protocol):
    for timeout, cancelled, expected in [(1, lambda: True, protocol.code("cancelled")), (0, None, protocol.code("timeout"))]:
        owned = case(protocol)
        code(lambda: owned.host.open(timeout=timeout, cancelled=cancelled), expected)
        assert owned.transports == []


@pytest.mark.parametrize("excluded", [True, -1, 2**32, "15"])
def test_invalid_public_process_filter_never_creates_transport(protocol, excluded):
    owned = case(protocol)
    with pytest.raises(ValueError):
        owned.host.enumerate_windows(excluded)
    with pytest.raises(ValueError):
        owned.host.foreground_window(excluded)
    assert owned.transports == []


def test_foreign_provider_or_numeric_id_is_not_rebound_before_activation(protocol):
    owned = case(protocol)
    for reference in (7, WindowReference("win32" if protocol.provider == "x11" else "x11", "a" * 32, "b" * 32, 7)):
        with pytest.raises(CaptureTargetUnavailableError) as failure:
            owned.host.resolve(reference)
        assert failure.value.code == protocol.code("reference_invalid")
    with pytest.raises(ValueError):
        owned.host.capture(WindowReference(protocol.provider, "a" * 32, "b" * 32, 7), cursor_capture=1)
    assert owned.transports == []


@pytest.mark.parametrize("error_code,error_type", [
    ("frame_pending", CaptureFramePendingError),
    ("frame_generation_changed", CaptureFramePendingError),
    ("reference_stale", CaptureTargetUnavailableError),
    ("cursor_unavailable", CaptureBackendUnavailableError),
    ("frame_budget_exceeded", CaptureBackendUnavailableError),
    ("pixel_format_unsupported", CaptureBackendUnavailableError),
])
def test_request_errors_preserve_connection_and_claim_for_next_frame(protocol, error_code, error_type):
    error_code = protocol.code(error_code)
    errors = [error_code]
    def handler(transport, command):
        if command["op"] == "capture" and errors:
            transport.respond(command, "error", code=errors.pop())
            return True
        return False
    owned = case(protocol, handler=handler)
    reference = owned.host.enumerate_windows()[0].reference
    with pytest.raises(error_type) as failure:
        owned.host.capture(reference, cursor_capture=True)
    assert failure.value.code == error_code
    assert owned.transports[0].killed == 0 and owned.host.authority == reference.authority
    assert owned.host.capture(reference, cursor_capture=True).window.reference == reference
    assert owned.host.close() is True


def test_claim_error_does_not_invalidate_a_different_window(protocol):
    def handler(transport, command):
        if command["op"] == "resolve" and command["reference"]["native_id"] == 8:
            transport.respond(command, "error", code=protocol.code("window_unavailable"))
            return True
        return False
    owned = case(protocol, handler=handler)
    reference = owned.host.enumerate_windows()[0].reference
    vanished = WindowReference(protocol.provider, reference.authority, f"{8:032x}", 8)
    with pytest.raises(CaptureTargetUnavailableError):
        owned.host.resolve(vanished)
    assert owned.host.capture(reference).window.reference == reference
    assert owned.transports[0].killed == 0


@pytest.mark.parametrize("reopen_failure", ["wrong_ack", "no_response", "start_failed"])
def test_reopen_failure_kills_and_retains_the_new_epoch(protocol, reopen_failure):
    transports = []
    def factory(command, **limits):
        index = len(transports)
        def handler(transport, request):
            if index == 0 or reopen_failure == "wrong_ack":
                transport.respond({**request, "request_id": 100}, result={"authority": transport.authority})
            return True
        transport = FakeTransport(protocol, command, **limits, authority=("a" if index == 0 else "b") * 32,
                                  handler=handler, complete=index == 0,
                                  start_failure=index > 0 and reopen_failure == "start_failed")
        transports.append(transport)
        return transport
    host = provider_type(protocol)(transport_factory=factory, command_factory=lambda: ["fixture"])
    code(lambda: host.open(), protocol.code("protocol_failed"))
    old_generation = host.snapshot()["generation"]
    expected = {"wrong_ack": protocol.code("protocol_failed"), "no_response": protocol.code("timeout"),
                "start_failed": protocol.code("transport_start_failed")}[reopen_failure]
    # The fake response is immediate; allow slow-host scheduling before its ACK.
    code(lambda: host.open(timeout=.2), expected)
    assert len(transports) == 2 and transports[1].killed == 1
    assert host.snapshot()["generation"] != old_generation
    assert host.snapshot()["phase"] == "failed" and host.authority is None
    assert host.snapshot()["transport_retained"] is True and host.close(timeout=.01) is False


def test_failed_cleanup_blocks_explicit_reopen_and_close_remains_false(protocol):
    owned = case(protocol, handler=lambda transport, command: True, complete=False)
    code(lambda: owned.host.open(timeout=.03), protocol.code("timeout"))
    for _ in range(2):
        code(lambda: owned.host.open(timeout=.03), protocol.code("cleanup_incomplete"))
    assert len(owned.transports) == 1
    assert owned.host.close(timeout=.01) is False and owned.host.close(timeout=.01) is False
    assert owned.host.snapshot()["transport_retained"] is True


def test_verified_cleanup_allows_explicit_open_but_never_automatic_restart(protocol):
    owned = case(protocol, handler=lambda transport, command: True)
    code(lambda: owned.host.open(timeout=.03), protocol.code("timeout"))
    code(lambda: owned.host.enumerate_windows(), protocol.code("reopen_required"))
    assert len(owned.transports) == 1
    owned.host._transport_factory = lambda command, **limits: FakeTransport(protocol, command, **limits, authority="b" * 32)
    owned.host.open()
    assert owned.host.authority == "b" * 32
    assert owned.host.close() is True


def test_close_interrupts_active_call_and_retains_incomplete_transport(protocol):
    entered = threading.Event()
    def handler(transport, command):
        if command["op"] == "capture":
            entered.set()
            return True
        return False
    owned = case(protocol, handler=handler, complete=False)
    reference = owned.host.enumerate_windows()[0].reference
    failures = []
    def capture():
        try:
            owned.host.capture(reference, timeout=2)
        except provider.WindowProcessProviderError as exc:
            failures.append(exc.code)
    thread = threading.Thread(target=capture)
    thread.start()
    assert entered.wait(1)
    assert owned.host.close(timeout=.02) is False
    thread.join(timeout=.5)
    assert not thread.is_alive() and failures == [protocol.code("closed")]
    assert owned.transports[0].killed == 1 and owned.host.snapshot()["transport_retained"] is True
    code(lambda: owned.host.open(), protocol.code("closed"))


def test_lock_deadline_includes_wait_and_never_dispatches_second_operation(protocol):
    entered = threading.Event()
    def handler(transport, command):
        if command["op"] == "capture":
            entered.set()
            return True
        return False
    owned = case(protocol, handler=handler)
    reference = owned.host.enumerate_windows()[0].reference
    failures = []
    def capture():
        try:
            owned.host.capture(reference, timeout=1)
        except provider.WindowProcessProviderError as exc:
            failures.append(exc.code)
    thread = threading.Thread(target=capture)
    thread.start()
    try:
        assert entered.wait(1)
        started = time.monotonic()
        code(lambda: owned.host.foreground_window(timeout=.04), protocol.code("timeout"))
        assert time.monotonic() - started < .5
        thread.join(timeout=.5)
        assert not thread.is_alive() and failures
        assert [item["op"] for item in owned.transports[0].calls] == ["open", "enumerate", "capture"]
        assert owned.transports[0].killed == 1 and owned.host.authority is None
    finally:
        owned.host.close(timeout=.05)
        thread.join(timeout=.5)


def test_old_waiter_cannot_invalidate_newly_opened_epoch(protocol, monkeypatch):
    owned = case(protocol, handler=lambda transport, command: True)
    code(lambda: owned.host.open(timeout=.02), protocol.code("timeout"))
    fresh = []
    def factory(command, **limits):
        transport = FakeTransport(protocol, command, **limits, authority="b" * 32)
        fresh.append(transport)
        return transport
    owned.host._transport_factory = factory
    entered, release, waiting = threading.Event(), threading.Event(), threading.Event()
    ensure_open = owned.host._ensure_open
    def delayed_open(*args, **kwargs):
        entered.set()
        assert release.wait(1)
        return ensure_open(*args, **kwargs)
    monkeypatch.setattr(owned.host, "_ensure_open", delayed_open)
    failures, reopened = [], []
    def reopen():
        try:
            owned.host.open(timeout=1)
            reopened.append(True)
        except Exception as exc:
            failures.append(getattr(exc, "code", type(exc).__name__))
    def waiter():
        try:
            owned.host.foreground_window(timeout=.5, cancelled=lambda: waiting.set() or False)
        except provider.WindowProcessProviderError as exc:
            failures.append(exc.code)
    opening, old_waiter = threading.Thread(target=reopen), threading.Thread(target=waiter)
    opening.start()
    try:
        assert entered.wait(1)
        old_waiter.start()
        assert waiting.wait(1)
        release.set()
        opening.join(timeout=1)
        old_waiter.join(timeout=1)
        assert not opening.is_alive() and not old_waiter.is_alive()
        assert reopened == [True] and failures == [protocol.code("epoch_changed")]
        assert owned.host.authority == "b" * 32 and fresh[0].killed == 0
    finally:
        release.set()
        owned.host.close(timeout=.05)
        opening.join(timeout=1)
        if old_waiter.ident is not None:
            old_waiter.join(timeout=1)


def test_deadline_is_checked_after_binary_parse(protocol, monkeypatch):
    owned = case(protocol)
    reference = owned.host.enumerate_windows()[0].reference
    decode = provider.decode_message
    def slow_decode(*args, **kwargs):
        time.sleep(.03)
        return decode(*args, **kwargs)
    monkeypatch.setattr(provider, "decode_message", slow_decode)
    code(lambda: owned.host.capture(reference, timeout=.01), protocol.code("timeout"))
    assert owned.transports[0].killed == 1


@pytest.mark.parametrize("stage", ["start", "send"])
def test_absolute_deadline_includes_start_and_command_queueing(protocol, monkeypatch, stage):
    original = getattr(FakeTransport, stage)
    def slow_operation(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        time.sleep(.03)
        return result
    monkeypatch.setattr(FakeTransport, stage, slow_operation)
    owned = case(protocol, complete=False)
    code(lambda: owned.host.open(timeout=.01), protocol.code("timeout"))
    assert owned.transports[0].killed == 1 and owned.host.authority is None
    assert owned.host.snapshot()["transport_retained"] is True


@pytest.mark.parametrize('operation,stage', [('open', 'worker_open_ack'),
                                            ('enumerate', 'request_reply')])
def test_timeout_diagnostic_identifies_operation_without_window_values(protocol, operation, stage, caplog):
    owned = case(protocol, handler=lambda _transport, command: command['op'] == operation)
    call = owned.host.open if operation == 'open' else owned.host.enumerate_windows
    code(lambda: call(timeout=.03), protocol.code('timeout'))
    record = next(row for row in caplog.records if row.message.startswith('Window provider timed out: '))
    diagnostic = json.loads(record.message.split(': ', 1)[1])
    assert diagnostic['operation'] == operation
    assert diagnostic['stage'] == stage
    assert diagnostic['transport']['contained'] is True
    assert diagnostic['elapsed_s'] >= .03
    assert set(diagnostic['transport']) == {'pid', 'running', 'contained', 'error', 'exit_code', 'thread_alive'}
    assert 'title' not in record.message and 'reference' not in record.message
    assert 'Fixture' not in record.message and 'private-fixture-worker' not in record.message
    assert owned.host.close() is True


def test_containment_is_rechecked_before_every_dispatch(protocol):
    owned = case(protocol, complete=False)
    owned.host.open()
    transport = owned.transports[0]
    transport.contained = False
    code(lambda: owned.host.enumerate_windows(), protocol.code("transport_failed"))
    assert [request["op"] for request in transport.calls] == ["open"]
    assert transport.killed == 1 and owned.host.authority is None
    assert owned.host.snapshot()["transport_retained"] is True


@pytest.mark.parametrize("operation", ["open", "enumerate", "foreground", "resolve", "capture", "suspend_capture"])
@pytest.mark.parametrize("lost", ["exit", "containment"])
def test_completed_queued_reply_cannot_publish_after_known_transport_loss(protocol, operation, lost):
    def handler(transport, command):
        if command["op"] != operation:
            return False
        info = window(protocol, transport.authority)
        if operation == "open":
            transport.respond(command, result={"authority": transport.authority})
        elif operation == "enumerate":
            transport.respond(command, "row", window=info)
            transport.respond(command, result={"count": 1})
        elif operation == "capture":
            transport.respond(command, "frame", frame=frame(info), pixels=b"\x00" * 8)
        elif operation == "suspend_capture":
            transport.respond(command, result=None)
        else:
            transport.respond(command, result=info)
        queued = b"".join(transport.chunks)
        transport.chunks.clear()
        transport.chunks.append(queued)
        if lost == "exit":
            transport.running = False
        else:
            transport.contained = False
        return True
    owned = case(protocol, handler=handler, complete=False)
    reference = WindowReference.from_dict(window(protocol, "a" * 32)["reference"])
    calls = {"open": owned.host.open, "enumerate": owned.host.enumerate_windows,
             "foreground": owned.host.foreground_window,
             "resolve": lambda: owned.host.resolve(reference),
             "capture": lambda: owned.host.capture(reference),
             "suspend_capture": owned.host.suspend_capture}
    code(calls[operation], protocol.code("transport_failed"))
    assert owned.host.authority is None and owned.transports[0].killed == 1
    assert owned.host.snapshot()["phase"] == "failed"
    assert owned.host.snapshot()["transport_retained"] is True
    code(owned.host.open, protocol.code("cleanup_incomplete"))
    assert len(owned.transports) == 1 and owned.host.close(timeout=.01) is False


def test_terminal_native_error_survives_already_reported_worker_exit(protocol):
    def handler(transport, command):
        if command["op"] == "capture":
            transport.respond(command, "error", code=protocol.code("connection_closed"))
            transport.running = False
            return True
        return False
    owned = case(protocol, handler=handler, complete=False)
    reference = owned.host.enumerate_windows()[0].reference
    with pytest.raises(CaptureBackendUnavailableError) as failure:
        owned.host.capture(reference)
    assert failure.value.code == protocol.code("connection_closed") and failure.value.terminal is True
    assert owned.host.authority is None and owned.transports[0].killed == 1
    assert owned.host.close(timeout=.01) is False


@pytest.mark.parametrize("complete, thread_alive", [(1, False), (True, True)])
def test_reopen_requires_literal_cleanup_success_and_a_dead_transport_thread(protocol, monkeypatch, complete, thread_alive):
    owned = case(protocol, handler=lambda transport, command: True)
    code(lambda: owned.host.open(timeout=.01), protocol.code("timeout"))
    transport = owned.transports[0]
    original = transport.snapshot
    monkeypatch.setattr(transport, "snapshot", lambda: {
        **original(), "cleanup": {"complete": complete}, "thread_alive": thread_alive,
    })
    code(owned.host.open, protocol.code("cleanup_incomplete"))
    assert len(owned.transports) == 1
    assert owned.host.close(timeout=.01) is False
    assert owned.host.snapshot()["transport_retained"] is True


def test_provider_width_identifier_is_retained_by_parent_commands_and_frames(protocol):
    native_id = (1 << (32 if protocol.provider == "x11" else 64)) - 1
    def handler(transport, command):
        info = window(protocol, transport.authority, native_id)
        if command["op"] == "enumerate":
            transport.respond(command, "row", window=info)
            transport.respond(command, result={"count": 1})
        elif command["op"] == "resolve":
            assert command["reference"] == info["reference"]
            transport.respond(command, result=info)
        elif command["op"] == "capture":
            assert command["reference"] == info["reference"]
            transport.respond(command, "frame", frame=frame(info), pixels=b"\x00" * 8)
        else:
            return False
        return True
    owned = case(protocol, handler=handler, partial=43)
    reference = owned.host.enumerate_windows()[0].reference
    assert reference.native_id == native_id
    assert owned.host.resolve(reference).reference == reference
    assert owned.host.capture(reference).window.reference == reference
    assert owned.host.close() is True


def test_duplicate_json_header_is_terminal_and_retains_transport(protocol):
    def handler(transport, command):
        raw = json.dumps({"kind": "reply", **command,
                          "result": {"authority": transport.authority}, "pixel_bytes": 0})
        raw = raw.replace('"pixel_bytes": 0', '"pixel_bytes": 0, "pixel_bytes": 0').encode()
        transport.queue(struct.pack("!I", len(raw)) + raw)
        return True
    owned = case(protocol, handler=handler, complete=False)
    code(owned.host.open, protocol.code("protocol_failed"))
    assert owned.transports[0].killed == 1 and owned.host.authority is None
    assert owned.host.snapshot()["transport_retained"] is True


def test_suspend_ack_keeps_same_live_worker_and_claim_for_resumed_capture(protocol):
    owned = case(protocol, partial=43)
    reference = owned.host.enumerate_windows()[0].reference
    first = owned.host.capture(reference)
    snapshot = owned.host.snapshot()
    assert owned.host.suspend_capture() is None
    assert owned.host.suspend_capture() is None
    assert owned.host.snapshot()["generation"] == snapshot["generation"]
    assert owned.host.authority == reference.authority
    assert owned.host.snapshot()["phase"] == "active"
    assert owned.host.snapshot()["transport_retained"] is True
    assert owned.host.snapshot()["cleanup"] is None
    assert owned.host.resolve(reference).reference == reference
    assert owned.host.capture(reference).window.reference == first.window.reference
    assert len(owned.transports) == 1 and owned.transports[0].killed == 0
    suspensions = [command for command in owned.transports[0].calls if command["op"] == "suspend_capture"]
    assert len(suspensions) == 2 and all(set(command) == {"op", "request_id", "generation"}
                                        for command in suspensions)
    assert owned.host.close() is True


@pytest.mark.parametrize("bad_ack", [False, True, 0, {"complete": True}])
def test_invalid_suspend_reply_fails_epoch_and_retains_unproved_cleanup(protocol, bad_ack):
    def handler(transport, command):
        if command["op"] == "suspend_capture":
            transport.respond(command, result=bad_ack)
            return True
        return False
    owned = case(protocol, handler=handler, complete=False)
    owned.host.open()
    code(owned.host.suspend_capture, protocol.code("protocol_failed"))
    assert owned.host.authority is None and owned.transports[0].killed == 1
    assert owned.host.snapshot()["transport_retained"] is True
    assert owned.host.close(timeout=.01) is False


@pytest.mark.parametrize("failure", ["timeout", "cancelled", "pending", "backend", "cleanup"])
def test_suspend_error_always_fails_the_epoch_and_preserves_finite_code(protocol, failure):
    cancelled = threading.Event()
    names = {"pending": "frame_pending", "backend": "cursor_unavailable", "cleanup": "native_cleanup_failed"}
    def handler(transport, command):
        if command["op"] == "suspend_capture":
            if failure in names:
                transport.respond(command, "error", code=protocol.code(names[failure]))
                transport.running = False  # The worker ends on release failure.
            elif failure == "cancelled":
                cancelled.set()
            return True
        return False
    owned = case(protocol, handler=handler, complete=False)
    reference = owned.host.enumerate_windows()[0].reference
    expected_type = {"pending": CaptureFramePendingError,
                     "backend": CaptureBackendUnavailableError}.get(failure, provider.WindowProcessProviderError)
    with pytest.raises(expected_type) as result:
        owned.host.suspend_capture(timeout=.025, cancelled=cancelled.is_set)
    assert result.value.code == protocol.code(names.get(failure, failure))
    assert getattr(result.value, "terminal", False) is True
    assert owned.host.authority is None and owned.transports[0].killed == 1
    assert owned.host.snapshot()["transport_retained"] is True
    code(lambda: owned.host.capture(reference), protocol.code("reopen_required"))
    assert owned.host.close(timeout=.01) is False


def test_frame_larger_than_camera_lane_keeps_window_bound_and_geometry(protocol):
    info = window(protocol, "a" * 32, width=4096, height=2049)
    info["geometry_revision"] = 3
    pixels = b"\x00" * (4096 * 2049 * 4)
    def handler(transport, command):
        if command["op"] == "capture":
            transport.respond(command, "frame", frame=frame(info), pixels=pixels)
            return True
        return False
    owned = case(protocol, handler=handler)
    reference = owned.host.enumerate_windows()[0].reference
    captured = owned.host.capture(reference, timeout=5)
    assert len(captured.packet.pixels) > 32 * 1024 * 1024
    assert captured.window.rect.left == -12 and captured.window.geometry_revision == 3
    assert owned.host.close() is True


def test_actual_imports_do_not_load_qt_or_native_libraries():
    program = """
import builtins, ctypes, importlib, sys
sys.path.insert(0, sys.argv[1])
original = builtins.__import__
def guarded(name, *args, **kwargs):
    if name == 'PySide6' or name.startswith('PySide6.'):
        raise AssertionError('Qt imported in private protocol')
    return original(name, *args, **kwargs)
builtins.__import__ = guarded
def denied(*args, **kwargs):
    raise AssertionError('Native library loaded during import')
ctypes.CDLL = denied
if hasattr(ctypes, 'WinDLL'):
    ctypes.WinDLL = denied
for name in ('screph_capture.window_worker_protocol',
             'screph_capture.window_worker',
             'screph_capture.window_process_provider',
             'screph_capture.x11_window_worker',
             'screph_capture.win32_window_worker',
             'screph_capture.x11_window_provider',
             'screph_capture.win32_window_provider',
             'screph_capture.x11_connection'):
    importlib.import_module(name)
assert not any(name == 'PySide6' or name.startswith('PySide6.') for name in sys.modules)
print('Qt/native-free imports passed')
"""
    result = subprocess.run([sys.executable, "-I", "-c", program, str(Path(__file__).resolve().parents[1])],
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Qt/native-free imports passed" in result.stdout


def test_common_window_transport_imports_when_all_concrete_platform_sources_are_omitted():
    program = """
import importlib.abc, sys
sys.path.insert(0, sys.argv[1])
class OmittedSources(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith(('PySide6',
            'screph_capture.x11_',
            'screph_capture.win32',
            'screph_capture.wgc',
            'screph_capture.x11_',
            'screph_capture.win32_')):
            raise ModuleNotFoundError('omitted source: ' + fullname)
sys.meta_path.insert(0, OmittedSources())
from screph_capture.window_worker_protocol import X11_PROTOCOL, WIN32_PROTOCOL
from screph_capture.window_worker import serve
from screph_capture.window_process_provider import WindowProcessProvider, worker_command
for protocol in (X11_PROTOCOL, WIN32_PROTOCOL):
    owner = WindowProcessProvider(protocol)
    assert owner.authority is None
    assert owner.close() is True
    assert worker_command(protocol)[-1] == protocol.worker_module
print('concrete-source-free imports passed')
"""
    result = subprocess.run([sys.executable, "-I", "-c", program, str(Path(__file__).resolve().parents[1])],
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "concrete-source-free imports passed" in result.stdout
