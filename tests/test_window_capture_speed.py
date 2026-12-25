"""Window frames by reference: shared pixel block, in-request frame wait, event-driven waits.

No display, Qt or account activity; the transport tests start a short-lived local Python child.
"""
from __future__ import annotations

import ctypes as C
from dataclasses import replace
import sys
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from screph_capture import shared_frame
from screph_capture import window_capture_session as session_module
from screph_capture import window_worker_protocol as wire
from screph_capture import win32_capture_abi as A
from screph_capture import win32_capture_native as native
from screph_capture import window_contracts
from screph_capture import window_process_provider as provider
from screph_capture import x11_window_provider
from screph_capture.contracts import CaptureBackendError, CaptureFramePendingError
from tests.test_window_process_provider import case, code, frame, window


# --- shared pixel block ---------------------------------------------------------------------

def test_shared_block_round_trip_keeps_one_block_until_a_larger_frame():
    writer, reader = shared_frame.SharedFrameWriter(), shared_frame.SharedFrameReader()
    try:
        first = writer.store(bytes(range(16)))
        described = writer.descriptor(first)
        assert described["bytes"] == 16 and reader.read(described) == bytes(range(16))
        second = writer.allocate(8)
        second.array[:] = 7
        assert writer.descriptor(second)["name"] == described["name"]
        assert reader.read(writer.descriptor(second)) == b"\x07" * 8
        with pytest.raises(shared_frame.SharedFrameError):
            writer.descriptor(first)  # replaced by the next frame
        with pytest.raises(shared_frame.SharedFrameError):
            first.array
        grown = writer.store(b"\x01" * (1 << 20))
        assert writer.descriptor(grown)["name"] != described["name"]
        assert reader.read(writer.descriptor(grown)) == b"\x01" * (1 << 20)
    finally:
        reader.close()
        writer.close()


@pytest.mark.parametrize("descriptor", [
    None, {}, {"name": "screph-frame-" + "a" * 32}, {"name": "other-" + "a" * 32, "bytes": 8},
    {"name": "screph-frame-" + "A" * 32, "bytes": 8}, {"name": "screph-frame-" + "a" * 32, "bytes": 0},
    {"name": "screph-frame-" + "a" * 32, "bytes": True},
    {"name": "screph-frame-" + "a" * 32, "bytes": window_contracts.MAX_WINDOW_FRAME_BYTES + 1},
    {"name": "screph-frame-" + "a" * 32, "bytes": 8, "extra": 1},
    {"name": "screph-sysv-", "bytes": 8}, {"name": "screph-sysv--1", "bytes": 8}, {"name": "screph-sysv-1x", "bytes": 8},
])
def test_reader_rejects_malformed_descriptors_before_touching_memory(descriptor):
    reader = shared_frame.SharedFrameReader()
    with pytest.raises(shared_frame.SharedFrameError):
        reader.read(descriptor)


def test_reader_rejects_a_missing_block_and_a_frame_larger_than_its_block():
    reader, writer = shared_frame.SharedFrameReader(), shared_frame.SharedFrameWriter()
    try:
        with pytest.raises(shared_frame.SharedFrameError):
            reader.read({"name": "screph-frame-" + "0" * 32, "bytes": 8})
        described = writer.descriptor(writer.store(b"\x00" * 8))
        with pytest.raises(shared_frame.SharedFrameError):
            reader.read({**described, "bytes": window_contracts.MAX_WINDOW_FRAME_BYTES})
    finally:
        reader.close()
        writer.close()


def test_metadata_only_validation_applies_the_window_frame_rules():
    info = window(wire.WIN32_PROTOCOL, "a" * 32)
    good = frame(info)
    assert window_contracts.validate_frame_metadata(good, 8).rect.width == 2
    for change, count in (({}, 4), ({"stride": 4}, 4), ({"sequence": 0}, 8), ({"pixel_format": "rgba8"}, 8),
                          ({"width": 3}, 8), ({"captured_at_ns": 0}, 8)):
        with pytest.raises(ValueError):
            window_contracts.validate_frame_metadata({**good, **change}, count)
    with pytest.raises(ValueError):
        window_contracts.validate_frame_metadata({**good, "window": {**info, "minimized": True}}, 8)
    with pytest.raises(ValueError):
        window_contracts.validate_frame_metadata(good, 8.0)


# --- parent provider --------------------------------------------------------------------------

def test_a_protocol_accepts_only_its_own_way_of_delivering_pixels(protocol_pair, monkeypatch):
    protocol, kind = protocol_pair
    monkeypatch.setattr(x11_window_provider, "X11_PROTOCOL", protocol)
    def handler(transport, command):
        if command["op"] != "capture":
            return False
        info = window(protocol, transport.authority)
        if kind == "shared_frame":
            writer = shared_frame.SharedFrameWriter()
            transport.keep = writer
            header = {"kind": kind, "op": "capture", "request_id": command["request_id"],
                      "generation": command["generation"], "frame": frame(info),
                      "shared": writer.descriptor(writer.store(b"\x00" * 8))}
            from screph_capture.live_protocol import encode_message
            transport.queue(encode_message(header, b"", max_frame_bytes=provider.MAX_WINDOW_FRAME_BYTES))
        else:
            from screph_capture.live_protocol import encode_message
            header = {"kind": "frame", "op": "capture", "request_id": command["request_id"],
                      "generation": command["generation"], "frame": frame(info)}
            transport.queue(encode_message(header, b"\x00" * 8, max_frame_bytes=provider.MAX_WINDOW_FRAME_BYTES))
        return True
    owned = case(protocol, handler=handler)
    reference = owned.host.enumerate_windows()[0].reference
    code(lambda: owned.host.capture(reference), protocol.code("protocol_failed"))
    assert owned.host.close()


# Both current providers use the block; a protocol that does not declare it must refuse it.
INLINE_PROTOCOL = replace(wire.X11_PROTOCOL, shared_frames=False, frame_wait=False)


@pytest.fixture(params=((wire.WIN32_PROTOCOL, "frame"), (INLINE_PROTOCOL, "shared_frame")),
                ids=("win32-inline", "inline-shared"))
def protocol_pair(request):
    return request.param


def test_a_shared_frame_naming_an_unknown_block_fails_the_protocol():
    protocol = wire.WIN32_PROTOCOL
    def handler(transport, command):
        if command["op"] != "capture":
            return False
        from screph_capture.live_protocol import encode_message
        header = {"kind": "shared_frame", "op": "capture", "request_id": command["request_id"],
                  "generation": command["generation"], "frame": frame(window(protocol, transport.authority)),
                  "shared": {"name": "screph-frame-" + "0" * 32, "bytes": 8}}
        transport.queue(encode_message(header, b"", max_frame_bytes=provider.MAX_WINDOW_FRAME_BYTES))
        return True
    owned = case(protocol, handler=handler)
    reference = owned.host.enumerate_windows()[0].reference
    code(lambda: owned.host.capture(reference), protocol.code("protocol_failed"))
    assert owned.host.close()


@pytest.mark.parametrize("protocol", (wire.WIN32_PROTOCOL, wire.X11_PROTOCOL), ids=("win32", "x11"))
def test_frame_wait_crosses_the_wire_bounded_by_half_of_the_timeout(protocol):
    owned = case(protocol)
    try:
        reference = owned.host.enumerate_windows()[0].reference
        owned.host.capture(reference)
        assert owned.transports[0].calls[-1]["wait_ms"] == 0
        owned.host.capture(reference, frame_wait=.25, timeout=5)
        assert owned.transports[0].calls[-1]["wait_ms"] == 250
        owned.host.capture(reference, frame_wait=1.0, timeout=.5)
        assert owned.transports[0].calls[-1]["wait_ms"] == 250
        for bad in (-.1, 1.5, float("nan"), True, "1"):
            with pytest.raises(ValueError):
                owned.host.capture(reference, frame_wait=bad)
    finally:
        assert owned.host.close()


def test_a_provider_without_frame_wait_refuses_it_instead_of_ignoring_it(monkeypatch):
    monkeypatch.setattr(x11_window_provider, "X11_PROTOCOL", INLINE_PROTOCOL)
    owned = case(INLINE_PROTOCOL)
    try:
        reference = owned.host.enumerate_windows()[0].reference
        owned.host.capture(reference)
        assert "wait_ms" not in owned.transports[0].calls[-1]
        with pytest.raises(ValueError):
            owned.host.capture(reference, frame_wait=.1)
    finally:
        assert owned.host.close()


def test_the_reply_is_awaited_on_the_transport_instead_of_a_sleep(protocol=wire.WIN32_PROTOCOL):
    release = threading.Event()
    def handler(transport, command):
        if command["op"] != "resolve":
            return False
        def later():
            release.wait(2)
            transport.respond(command, result=window(protocol, transport.authority))
        threading.Thread(target=later, daemon=True).start()
        return True
    owned = case(protocol, handler=handler)
    try:
        reference = owned.host.enumerate_windows()[0].reference
        waits = owned.transports[0].output_waits
        threading.Timer(.05, release.set).start()
        assert owned.host.resolve(reference, timeout=2).reference == reference
        assert owned.transports[0].output_waits > waits
    finally:
        assert owned.host.close()


# --- native pixels ------------------------------------------------------------------------------

def _reference_straight(pixels: bytes) -> bytes:
    """The arithmetic of the contract, written pixel by pixel."""
    output = bytearray(pixels)
    for offset in range(0, len(output), 4):
        alpha = output[offset + 3]
        if alpha == 255:
            continue
        if any(value > alpha for value in output[offset:offset + 3]):
            raise ValueError("not premultiplied")
        if alpha:
            for channel in range(3):
                output[offset + channel] = (output[offset + channel] * 255 + alpha // 2) // alpha
    return bytes(output)


@pytest.mark.parametrize("opaque_share", [1.0, .999, .5, 0.0])
def test_straight_bgra_matches_the_pixelwise_arithmetic(opaque_share):
    random = np.random.default_rng(int(opaque_share * 1000))
    count = 5000
    alpha = np.where(random.random(count) < opaque_share, 255, random.integers(0, 255, count)).astype(np.uint8)
    colors = (random.integers(0, 256, (count, 3)) * (alpha[:, None] / 255.0)).astype(np.uint8)
    pixels = np.concatenate([colors, alpha[:, None]], axis=1).astype(np.uint8).tobytes()
    assert native.straight_bgra(pixels) == _reference_straight(pixels)
    if opaque_share == 1.0:
        assert native.straight_bgra(pixels) is pixels
    target = np.frombuffer(bytearray(pixels), dtype=np.uint8)
    assert native.bgra_is_opaque(target) is (opaque_share == 1.0)
    native.straighten_bgra_array(target)
    assert target.tobytes() == _reference_straight(pixels)


def test_in_place_straightening_rejects_pixels_that_are_not_premultiplied():
    target = np.frombuffer(bytearray(bytes([1, 2, 3, 255, 9, 0, 0, 4])), dtype=np.uint8)
    with pytest.raises(CaptureBackendError, match="^win32_pixel_format_unsupported$"):
        native.straighten_bgra_array(target)


def test_mapped_rows_are_copied_once_into_a_frame_sized_array_with_and_without_padding():
    storage = C.create_string_buffer(bytes([1, 2, 3, 255, 9, 9, 9, 9, 4, 5, 6, 128, 8, 8, 8, 8]))
    target = np.zeros(8, dtype=np.uint8)
    native.copy_mapped_rows_into(A.MappedResource(C.addressof(storage), 8, 16), 1, 2, target)
    assert target.tobytes() == bytes([1, 2, 3, 255, 4, 5, 6, 128])
    packed = C.create_string_buffer(bytes([1, 2, 3, 255, 4, 5, 6, 128]))
    target[:] = 0
    native.copy_mapped_rows_into(A.MappedResource(C.addressof(packed), 4, 8), 1, 2, target)
    assert target.tobytes() == bytes([1, 2, 3, 255, 4, 5, 6, 128])
    for wrong in (np.zeros(4, dtype=np.uint8), np.zeros(8, dtype=np.uint16), np.zeros((2, 4), dtype=np.uint8)):
        with pytest.raises(CaptureBackendError, match="^win32_pixel_buffer_invalid$"):
            native.copy_mapped_rows_into(A.MappedResource(C.addressof(packed), 4, 8), 1, 2, wrong)


def _waiting_native(results):
    owner = native.NativeWin32.__new__(native.NativeWin32)
    owner._thread = threading.get_ident()
    owner._closed = False
    owner._frame_store = None
    owner.assert_item = lambda item: None
    item = object()
    owner._active = native._Pipeline(item, None, None, 2, 1, False, 1, (0, 0, 2, 1, True, False))
    calls = []
    def capture_active(active, selected, after_ns, *, retry_until):
        calls.append(after_ns)
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result
    owner._capture_active = capture_active
    return owner, item, calls


def _not_newer():
    return A.failure(CaptureFramePendingError, "win32_frame_not_newer")


def test_capture_waits_inside_the_request_for_a_newer_frame(monkeypatch):
    monkeypatch.setattr(native, "FRAME_WAIT_POLL_SECONDS", 0)
    fresh = native.NativeFrame(2, 1, 500, 1, b"\x00" * 8)
    owner, item, calls = _waiting_native([_not_newer(), None, _not_newer(), fresh])
    options = dict(width=2, height=1, cursor_capture=False, geometry=(0, 0, 2, 1, True, False), after_ns=400)
    assert owner.capture_item(item, wait_ms=1000, **options) is fresh
    assert calls == [400] * 4 and owner._active.latest is fresh


def test_without_a_wait_the_missing_frame_is_reported_at_once(monkeypatch):
    monkeypatch.setattr(native, "FRAME_WAIT_POLL_SECONDS", 0)
    options = dict(width=2, height=1, cursor_capture=False, geometry=(0, 0, 2, 1, True, False), after_ns=400)
    owner, item, calls = _waiting_native([_not_newer(), _not_newer()])
    with pytest.raises(CaptureFramePendingError, match="^win32_frame_not_newer$"):
        owner.capture_item(item, **options)
    assert len(calls) == 1
    owner, item, calls = _waiting_native([None, None])
    assert owner.capture_item(item, **options) is None and len(calls) == 1


def test_the_wait_is_bounded_and_other_pending_reasons_end_it(monkeypatch):
    options = dict(width=2, height=1, cursor_capture=False, geometry=(0, 0, 2, 1, True, False), after_ns=400)
    owner, item, calls = _waiting_native([_not_newer()] * 10000)
    started = time.perf_counter()
    with pytest.raises(CaptureFramePendingError, match="^win32_frame_not_newer$"):
        owner.capture_item(item, wait_ms=40, **options)
    assert .03 <= time.perf_counter() - started < 1 and 1 < len(calls) < 10000
    changed = A.failure(CaptureFramePendingError, "win32_frame_generation_changed")
    owner, item, calls = _waiting_native([changed, None])
    with pytest.raises(CaptureFramePendingError, match="^win32_frame_generation_changed$"):
        owner.capture_item(item, wait_ms=1000, **options)
    assert len(calls) == 1
    for bad in (-1, True, 1.0, native.MAX_FRAME_WAIT_MS + 1):
        with pytest.raises(Exception):
            owner.capture_item(item, wait_ms=bad, **options)


# --- session ------------------------------------------------------------------------------------

def test_a_ticket_wakes_its_waiter_when_the_result_arrives():
    ticket = session_module.WindowRequestTicket(1, "capture", 1, 1, time.monotonic() + 5)
    assert ticket.wait(0) is None
    result = session_module.WindowRequestResult(1, "capture", 1, 1)
    threading.Timer(.05, ticket._complete, args=(result,)).start()
    started = time.perf_counter()
    assert ticket.wait(5) is result and time.perf_counter() - started < 2
    assert ticket.wait(0) is result and ticket.poll() is result
    for bad in (-1, float("inf"), "1", None):
        with pytest.raises(ValueError):
            ticket.wait(bad)


def test_session_forwards_the_frame_wait_and_validates_it():
    calls = []
    class Provider:
        error_codes = frozenset()
        authority = "a" * 32
        def open(self, **_):
            pass
        def resolve(self, reference, **_):
            return info
        def capture(self, reference, *, cursor_capture, after_ns, frame_wait, timeout, cancelled):
            calls.append(frame_wait)
            return window_contracts.WindowFrame.from_payload(frame(raw), b"\x00" * 8)
        def close(self, timeout):
            return True
    raw = window(wire.WIN32_PROTOCOL, "a" * 32)
    info = window_contracts.WindowInfo.from_dict(raw)
    session = session_module.WindowCaptureSession(provider_factory=Provider)
    def done(ticket):
        deadline = time.monotonic() + 5
        while (result := ticket.wait(.05)) is None:
            assert time.monotonic() < deadline
        return result
    try:
        assert done(session.open()).ok and done(session.select(info.reference)).ok
        assert done(session.capture()).ok and done(session.capture(frame_wait=.25)).ok
        assert calls == [0.0, .25]
        for bad in (-.1, 1.01, float("nan"), True, "1"):
            with pytest.raises(ValueError):
                session.capture(frame_wait=bad)
    finally:
        session.request_close()


# --- transport ------------------------------------------------------------------------------------

@pytest.mark.skipif(sys.platform != "win32", reason="native Windows pipe wake-up")
@pytest.mark.parametrize("atomic_owner", [True, False], ids=("atomic", "job"))
def test_transport_wakes_on_reply_and_on_command_without_timer_polling(tmp_path, atomic_owner):
    from screph_process.pipe_transport import BoundedProcessTransport
    from screph_process import pipe_transport_windows_atomic as atomic
    echo = ("import sys\nwhile True:\n    line = sys.stdin.buffer.readline()\n    if not line: break\n"
            "    sys.stdout.buffer.write(line); sys.stdout.buffer.flush()\n")
    worker = BoundedProcessTransport(
        [sys.executable, "-u", "-I", "-c", echo], cwd=str(tmp_path), max_command_bytes=1 << 16,
        max_stdout_bytes=1 << 20,
        process_owner_factory=atomic.WindowsAtomicPipeProcessOwner if atomic_owner else None)
    worker.start()
    try:
        deadline = time.monotonic() + 20
        while not worker.snapshot()["running"]:
            assert time.monotonic() < deadline and not worker.snapshot()["error"]
            time.sleep(.01)
        def round_trip(message):
            worker.send(message)
            received, started = b"", time.perf_counter()
            while not received.endswith(b"\n"):
                assert worker.wait_output(10) and time.perf_counter() - started < 10
                received += worker.drain()[0]
            assert received == message
            return time.perf_counter() - started
        round_trip(b"warm\n")  # the child interpreter may still be starting
        times = sorted(round_trip(b"ping %d\n" % index) for index in range(30))
        # A polling owner pays about one 15.6 ms timer tick per hop; a woken one a fraction of it.
        assert times[len(times) // 2] < .008
        assert round_trip(b"x" * 60000 + b"\n") < 5
        assert worker.wait_output(.05) is False  # nothing arrives: the wait ends by its timeout
    finally:
        started = time.monotonic()
        worker.kill()
        while worker.snapshot()["thread_alive"]:
            assert time.monotonic() - started < 10
            time.sleep(.01)
    state = worker.snapshot()
    assert state["cleanup"]["complete"] is True and state["cleanup"]["errors"] == ()
    assert worker.wait_output(5) is True  # an ended transport never blocks its consumer


def test_wait_output_validates_its_timeout(tmp_path):
    from screph_process.pipe_transport import BoundedProcessTransport
    worker = BoundedProcessTransport([sys.executable], cwd=str(tmp_path), max_command_bytes=16, max_stdout_bytes=16)
    for bad in (-1, float("inf"), float("nan"), "1", None):
        with pytest.raises(ValueError):
            worker.wait_output(bad)
    assert worker.wait_output(0) is True  # never started: nothing to wait for
