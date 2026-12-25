"""Windows ABI/readback validation and opt-in capture of our own fixture only."""

import ctypes as C
import json
import os
import subprocess
import sys
import threading
from unittest.mock import ANY, Mock
import uuid

import numpy as np
import pytest

from screph_capture import win32_capture_abi as A
from screph_capture import win32_capture_native as module
from screph_capture.contracts import (
    CaptureBackendError, CaptureBackendUnavailableError, CaptureFramePendingError,
    CaptureTargetUnavailableError,
)
from screph_capture.shared_frame import SharedFrameWriter


def test_abi_fixed_width_and_sdk_layouts():
    assert C.sizeof(A.HRESULT) == C.sizeof(A.DWORD) == C.sizeof(A.LONG) == 4
    assert C.sizeof(A.BOOLEAN) == 1
    assert C.sizeof(A.GUID) == 16 and C.sizeof(A.SizeInt32) == 8
    assert C.sizeof(A.TextureDescription) == 44
    assert C.sizeof(A.MappedResource) == (16 if C.sizeof(C.c_void_p) == 8 else 12)
    assert C.sizeof(A.Box) == 24
    assert bytes(A.IID_ITEM_CLOSED) == uuid.UUID("e9c610c0-a68c-5bd9-8021-8589346eeee2").bytes_le
    assert bytes(A.IID_MULTITHREAD) == uuid.UUID("9b7e4e00-342c-4106-a19f-4f2704f689f0").bytes_le


@pytest.mark.parametrize("duration", [1, 123456789, (2**63 - 1) // 100])
def test_system_relative_timespan_is_preserved_in_qpc_nanoseconds(duration):
    assert module.native_timestamp_ns(duration) == duration * 100


@pytest.mark.parametrize("duration", [0, -1, True, 1.0, (2**63 - 1) // 100 + 1])
def test_invalid_native_timestamp_is_not_replaced_with_receipt_time(duration):
    with pytest.raises(CaptureBackendError, match="^win32_timestamp_invalid$"):
        module.native_timestamp_ns(duration)


def test_premultiplied_bgra_conversion_preserves_alpha_and_rounding():
    assert module.straight_bgra(bytes([0, 0, 0, 0, 32, 64, 128, 128, 1, 2, 3, 255])) == (
        bytes([0, 0, 0, 0, 64, 128, 255, 128, 1, 2, 3, 255]))
    pixels = bytes([1, 2, 3, 255]) * 3
    assert module.straight_bgra(pixels) is pixels


@pytest.mark.parametrize("pixels", [bytes([0, 0, 1, 0]), bytes([129, 0, 0, 128])])
def test_nonpremultiplied_native_colors_are_rejected_instead_of_guessing(pixels):
    with pytest.raises(CaptureBackendError, match="^win32_pixel_format_unsupported$"):
        module.straight_bgra(pixels)


def test_alpha_conversion_matches_integer_reference_for_every_valid_component_and_opacity():
    source = bytearray()
    expected = bytearray()
    for alpha in range(256):
        for color in range(alpha + 1):
            components = (color, alpha - color, alpha // 2)
            source.extend((*components, alpha))
            expected.extend((*((value * 255 + alpha // 2) // max(alpha, 1)
                                for value in components), alpha))
    assert module.straight_bgra(bytes(source)) == bytes(expected)


def test_alpha_conversion_skips_opaque_and_transparent_chunks_without_mutating_source():
    transparent = bytes(65536 * 4)
    opaque = bytes([10, 30, 70, 255]) * 65536
    mixed = bytes([32, 64, 128, 128, 0, 0, 0, 0, 1, 2, 3, 255])
    source = opaque + transparent + mixed + opaque
    expected = opaque + transparent + bytes([64, 128, 255, 128, 0, 0, 0, 0, 1, 2, 3, 255]) + opaque
    before = bytes(source)
    assert module.straight_bgra(source) == expected
    assert source == before


@pytest.mark.parametrize("prefix", [bytes(65536 * 4), bytes([1, 2, 3, 255]) * 65536],
                         ids=("transparent", "opaque"))
def test_alpha_conversion_still_rejects_invalid_color_after_skipped_chunk(prefix):
    with pytest.raises(CaptureBackendError, match="^win32_pixel_format_unsupported$"):
        module.straight_bgra(prefix + bytes([0, 1, 0, 0]))


def test_readback_copies_defined_rows_without_scanline_padding():
    storage = C.create_string_buffer(bytes([1, 2, 3, 255, 99, 99, 99, 99,
                                           4, 5, 6, 128, 98, 98, 98, 98]))
    mapped = A.MappedResource(C.addressof(storage), 8, 0)
    assert module.copy_mapped_rows(mapped, 1, 2) == bytes([1, 2, 3, 255, 4, 5, 6, 128])


@pytest.mark.parametrize("pointer,pitch,width,height", [
    (0, 4, 1, 1), (1, 3, 1, 1), (1, 2**31, 1, 2),
    ((1 << (C.sizeof(A.PVOID) * 8)) - 2, 4, 1, 1),
])
def test_invalid_native_map_is_rejected_before_any_pointer_read(monkeypatch, pointer, pitch, width, height):
    monkeypatch.setattr(C, "string_at", lambda *_: pytest.fail("Invalid native pointer was read"))
    with pytest.raises(CaptureBackendError, match="^win32_pixel_buffer_invalid$"):
        module.copy_mapped_rows(A.MappedResource(pointer, pitch, 0), width, height)


@pytest.mark.parametrize("size", [(0, 1), (1, 0), (True, 1), (32769, 1), (8192, 8192)])
def test_frame_allocation_is_bounded(size):
    with pytest.raises(CaptureBackendError, match="^win32_frame_budget_exceeded$"):
        module.validate_dimensions(*size)


def test_closed_delegate_is_agile_and_lives_until_final_native_release():
    event = threading.Event()
    delegate = A.ClosedDelegate(event)
    address = delegate.pointer.value
    owned = A.ComPointer(address)
    queried = owned.query(A.IID_ITEM_CLOSED)
    agile = owned.query(A.IID_AGILE)
    assert address in A._LIVE_DELEGATES and delegate._references == 3
    owned.hresult(3, [A.PVOID, A.PVOID], None, None)
    assert event.is_set()
    delegate.release_owner()
    queried.release()
    assert address in A._LIVE_DELEGATES
    agile.release()
    assert address not in A._LIVE_DELEGATES
    # owned was only an ABI call view of the owner's reference, already released.
    owned.pointer = A.PVOID()


class FakeCom:
    def __init__(self, address):
        self.pointer = A.PVOID(address)
        self.calls = []
        self.handlers = {}
        self.queries = {}
        self.releases = 0
        self.closes = 0

    def hresult(self, slot, arguments, *values):
        self.calls.append((slot, values))
        callback = self.handlers.get(slot)
        if callback:
            callback(*values)

    def call(self, slot, result, arguments, *values):
        self.hresult(slot, arguments, *values)

    def query(self, iid):
        result = self.queries.get(bytes(iid))
        if isinstance(result, Exception):
            raise result
        if result is None:
            raise AssertionError("Unexpected COM interface")
        return result

    def close_object(self):
        self.closes += 1

    def release(self):
        self.releases += 1


def output_pointer(address):
    def output(*values):
        C.cast(values[-1], A.PPVOID)[0] = address
    return output


def native_shell():
    native = module.NativeWin32.__new__(module.NativeWin32)
    native._thread = threading.get_ident()
    native._closed = False
    native._active = None
    native._generation = 0
    native._device = FakeCom(10)
    native._context = FakeCom(11)
    native._winrt_device = FakeCom(12)
    native._items = {}
    native._frame_store = None
    native.pump_events = lambda: None
    native.assert_item = lambda item: None
    return native


def test_every_session_uses_retained_item_and_close_does_not_unsubscribe_item(monkeypatch):
    native = native_shell()
    item = module.NativeItem(999, FakeCom(77), threading.Event(), Mock(), C.c_int64(42), (1, 2, "class"))
    item.pointer.handlers[7] = lambda out: C.memmove(out, C.byref(A.SizeInt32(18, 17)), 8)
    pool, session, cursor = FakeCom(20), FakeCom(21), FakeCom(22)
    native._pool_factory = FakeCom(13)
    native._pool_factory.handlers[6] = output_pointer(20)
    pool.handlers[10] = output_pointer(21)
    session.queries[bytes(A.IID_SESSION2)] = cursor
    enabled = [0]
    cursor.handlers[7] = lambda value: enabled.__setitem__(0, value)
    cursor.handlers[6] = lambda out: C.cast(out, C.POINTER(A.BOOLEAN)).__setitem__(0, enabled[0])
    monkeypatch.setattr(A, "ComPointer", lambda pointer: {20: pool, 21: session}[pointer.value])
    geometry = (5, 6, 2, 1, True, False)
    native._start_pipeline(item, 2, 1, False, geometry)
    pool_size = native._pool_factory.calls[0][1][-2]
    assert (pool_size.Width, pool_size.Height) == (2, 1)
    assert pool.calls[0][1][0].value == 77  # item pointer, deliberately not HWND=999.
    assert not item.closed.is_set()
    native.suspend_item(item)
    assert pool.closes == session.closes == 1
    assert item.pointer.releases == 0 and not item.delegate.release_owner.called
    assert not any(slot == 9 for slot, _ in item.pointer.calls)
    native._start_pipeline(item, 2, 1, True, geometry)
    assert [values[0].value for slot, values in pool.calls if slot == 10] == [77, 77]
    assert enabled[0] == 1 and native._active.generation == 2
    native._stop_pipeline()


def test_missing_cursor_interface_fails_requested_false_too():
    session = FakeCom(21)
    session.queries[bytes(A.IID_SESSION2)] = A.HResultError(A.E_NOINTERFACE)
    with pytest.raises(CaptureBackendUnavailableError, match="^win32_cursor_unavailable$"):
        module.NativeWin32._set_cursor(session, False)


def test_cursor_property_readback_must_match_requested_value():
    session, cursor = FakeCom(21), FakeCom(22)
    session.queries[bytes(A.IID_SESSION2)] = cursor
    cursor.handlers[6] = lambda out: C.cast(out, C.POINTER(A.BOOLEAN)).__setitem__(0, 1)
    with pytest.raises(CaptureBackendUnavailableError, match="^win32_cursor_unavailable$"):
        module.NativeWin32._set_cursor(session, False)
    assert cursor.releases == 1


def readback_fixture(monkeypatch, *, format=A.DXGI_FORMAT_BGRA8, width=3, height=2):
    native = native_shell()
    surface, access, texture, staging = [FakeCom(value) for value in (30, 31, 32, 33)]
    surface.queries[bytes(A.IID_DXGI_ACCESS)] = access
    access.handlers[3] = output_pointer(32)
    texture.handlers[10] = lambda out: C.memmove(out, C.byref(A.TextureDescription(
        width, height, 1, 1, format, A.SampleDescription(1, 0), 0, 0, 0, 0)), 44)
    native._device.handlers[5] = output_pointer(33)
    native._active = module._Pipeline(Mock(), FakeCom(20), FakeCom(21), 1, 2, False, 1,
                                      (5, 6, 1, 2, True, False))
    storage = C.create_string_buffer(bytes([0, 0, 128, 128, 98, 98, 98, 98,
                                           0, 0, 255, 255, 97, 97, 97, 97]))
    native._context.handlers[14] = lambda *values: C.memmove(
        values[-1], C.byref(A.MappedResource(C.addressof(storage), 8, 16)), C.sizeof(A.MappedResource))
    monkeypatch.setattr(A, "ComPointer", lambda pointer: {32: texture, 33: staging}[pointer.value])
    return native, surface, access, texture, staging


def test_texture_readback_crops_only_contentsize_and_unmaps_after_owned_copy(monkeypatch):
    native, surface, access, texture, staging = readback_fixture(monkeypatch)
    assert native._read_texture(surface, 1, 2, retry_until=0) == bytes([0, 0, 255, 128, 0, 0, 255, 255])
    copy = next(values for slot, values in native._context.calls if slot == 46)
    box = C.cast(copy[-1], C.POINTER(A.Box)).contents
    assert (box.left, box.top, box.right, box.bottom) == (0, 0, 1, 2)
    assert [slot for slot, _ in native._context.calls] == [46, 14, 15]
    assert texture.releases == access.releases == 1


@pytest.mark.parametrize("format,width,height,code", [
    (28, 3, 2, "win32_pixel_format_unsupported"),
    (87, 3, 1, "win32_frame_generation_changed"),
])
def test_invalid_texture_never_allocates_or_reads_native_memory(monkeypatch, format, width, height, code):
    native, surface, access, texture, staging = readback_fixture(monkeypatch, format=format, width=width, height=height)
    with pytest.raises(CaptureBackendError, match="^" + code + "$"):
        native._read_texture(surface, 1, 2, retry_until=0)
    assert not native._device.calls and not native._context.calls
    assert texture.releases == access.releases == 1


def test_map_conversion_error_still_unmaps_and_releases_texture(monkeypatch):
    native, surface, access, texture, staging = readback_fixture(monkeypatch)
    monkeypatch.setattr(module, "straight_bgra", lambda _: (_ for _ in ()).throw(RuntimeError("conversion")))
    with pytest.raises(RuntimeError, match="conversion"):
        native._read_texture(surface, 1, 2, retry_until=0)
    assert [slot for slot, _ in native._context.calls][-1] == 15
    assert texture.releases == access.releases == 1


def _band_fixture(monkeypatch, copies, *, style=0, timestamps=(50,)):
    """A two-pixel wide surface with 1040 rows and nonzero pitch padding."""
    native, surface, _, _, _ = readback_fixture(monkeypatch, width=2, height=1040)
    native._user32 = Mock()
    native._user32.GetWindowLongW.return_value = style
    active = native._active
    active.width, active.height = 2, 1040
    active.geometry = (0, 0, 2, 1040, True, False)
    active.latest = module.NativeFrame(2, 1040, 100, 1, bytes(8320))
    frames = {}
    queue = []
    for index, timestamp in enumerate(timestamps, 40):
        frame = frames[index] = FakeCom(index)
        frame.handlers[6] = output_pointer(30)
        frame.handlers[7] = lambda out, stamp=timestamp: C.cast(out, C.POINTER(C.c_int64)).__setitem__(0, stamp)
        frame.handlers[8] = lambda out: C.memmove(out, C.byref(A.SizeInt32(2, 1040)), 8)
        queue.extend([index, 0])  # TryGetNextFrame, then the bounded drain.
    active.pool.handlers[7] = lambda out: output_pointer(queue.pop(0) if queue else 0)(out)
    com = A.ComPointer
    objects = {**frames, 30: surface}
    monkeypatch.setattr(A, "ComPointer", lambda ptr: objects[ptr.value] if ptr.value in objects else com(ptr))
    buffers = [C.create_string_buffer(b"".join(row * 2 + b"\xff" * 4 for row in rows))
               for rows in copies]
    maps = iter(buffers)

    def map_texture(*args):
        mapped = A.MappedResource(C.addressof(next(maps)), 12, 0)
        C.memmove(args[-1], C.byref(mapped), C.sizeof(mapped))

    native._context.handlers[14] = map_texture

    def capture(wait_ms=500):
        return native.capture_item(active.item, width=2, height=1040, cursor_capture=False,
                                   geometry=active.geometry, after_ns=100, wait_ms=wait_ms)

    return native, capture, list(frames.values())


_BLACK = bytes([0, 0, 0, 255])
_COLOR = bytes([5, 10, 15, 255])
_EMPTY = bytes(4)


@pytest.mark.parametrize("start", range(8))
def test_band_prefilter_cannot_miss_an_unaligned_run_and_checks_the_full_width(start):
    rows = np.zeros((16, 5, 4), dtype=np.uint8)
    rows[:, :, 3] = 255
    rows[start:start + 8] = 0
    assert module._has_zero_band(rows.ravel(), 5)
    rows[start, -1, 3] = 255
    assert not module._has_zero_band(rows.ravel(), 5)


@pytest.mark.parametrize("start", [0, 260, 520])
@pytest.mark.parametrize("shared", [False, True])
def test_zero_bgra_band_recopies_same_surface_before_conversion_or_publication(monkeypatch, start, shared):
    torn = [_COLOR] * 1040
    torn[start:start + 520] = [_EMPTY] * 520
    native, capture, frames = _band_fixture(monkeypatch, [torn, [_COLOR] * 1040])
    if shared:
        native._frame_store = SharedFrameWriter()
    monkeypatch.setattr(module.time, "sleep", lambda _: pytest.fail("No settling delay"))
    monkeypatch.setattr(module, "straighten_bgra_array", lambda _: pytest.fail("Converted a torn frame"))
    try:
        result = capture()
        assert result.captured_at_ns == 5000 and result is native._active.latest
        pixels = result.pixels.array.tobytes() if shared else result.pixels
        assert pixels == _COLOR * 2080
        assert frames[0].closes == frames[0].releases == 1
        assert [slot for slot, _ in native._context.calls] == [46, 14, 15] * 2
        assert len(native._device.calls) == 1
    finally:
        if shared:
            native._frame_store.close()


@pytest.mark.parametrize("rows,style", [
    ([_BLACK] * 1040, 0),
    ([_BLACK] * 520 + [_COLOR] * 520, 0),
    ([_EMPTY] * 2 + [_COLOR] * 1038, 0),
    ([_EMPTY] * 520 + [_COLOR] * 520, A.WS_EX_LAYERED),
    ([_EMPTY] * 1040, A.WS_EX_NOREDIRECTIONBITMAP),
])
def test_opaque_black_and_intentional_transparency_are_valid(monkeypatch, rows, style):
    native, capture, _ = _band_fixture(monkeypatch, [rows], style=style)
    if _EMPTY not in rows:
        monkeypatch.setattr(module, "_has_zero_band", lambda *_: pytest.fail("Rescanned opaque pixels"))
    assert capture().pixels == b"".join(row * 2 for row in rows)
    assert [slot for slot, _ in native._context.calls] == [46, 14, 15]


@pytest.mark.parametrize("recovered", [True, False])
def test_repeated_damage_allows_one_strictly_newer_surface_and_never_caches_a_failure(monkeypatch, recovered):
    torn = [_EMPTY] * 520 + [_COLOR] * 520
    native, capture, frames = _band_fixture(monkeypatch, [torn, torn, torn, [_BLACK] * 1040 if recovered else torn],
                                            timestamps=(50, 50, 51))
    if recovered:
        result = capture()
        assert result.captured_at_ns == 5100 and result.pixels == _BLACK * 2080
    else:
        with pytest.raises(CaptureFramePendingError, match="^win32_frame_incomplete$"):
            capture()
        assert native._active.latest is None
        assert capture(wait_ms=0) is None
    assert all(f.closes == f.releases == 1 for f in frames)
    assert not any(slot == 6 for slot, _ in frames[1].calls)
    assert [slot for slot, _ in native._context.calls] == [46, 14, 15] * 4


def test_zero_frame_wait_can_recopy_but_cannot_poll_again(monkeypatch):
    torn = [_EMPTY] * 1040
    native, capture, frames = _band_fixture(monkeypatch, [torn, torn], timestamps=(50, 51))
    monkeypatch.setattr(module.time, "sleep", lambda _: pytest.fail("No frame wait requested"))
    with pytest.raises(CaptureFramePendingError, match="^win32_frame_incomplete$"):
        capture(wait_ms=0)
    assert [slot for slot, _ in native._context.calls] == [46, 14, 15] * 2
    assert frames[0].closes == 1 and not frames[1].calls


def test_exhausted_frame_wait_does_not_restart_the_budget_after_a_bad_surface(monkeypatch):
    torn = [_EMPTY] * 1040
    native, capture, frames = _band_fixture(monkeypatch, [torn, torn])
    clock = [4.0]
    monkeypatch.setattr(module.time, "perf_counter", lambda: clock[0])
    monkeypatch.setattr(module.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    with pytest.raises(CaptureFramePendingError, match="^win32_frame_incomplete$"):
        capture(wait_ms=10)
    assert clock[0] == pytest.approx(4.01)
    assert frames[0].closes == 1 and native._active.latest is None


def test_integrity_retry_obeys_original_deadline_and_item_lifetime(monkeypatch):
    torn = [_EMPTY] * 1040
    native, capture, _ = _band_fixture(monkeypatch, [torn])
    clock = [1.0]
    monkeypatch.setattr(module.time, "perf_counter", lambda: clock[0])
    native._context.handlers[15] = lambda *_: clock.__setitem__(0, 1.5)
    with pytest.raises(CaptureFramePendingError, match="^win32_frame_incomplete$"):
        capture()
    assert native._active.latest is None
    assert [slot for slot, _ in native._context.calls] == [46, 14, 15]

    native, capture, frames = _band_fixture(monkeypatch, [torn])

    def close(*_):
        native.assert_item = Mock(side_effect=A.failure(CaptureTargetUnavailableError, "win32_reference_stale"))

    native._context.handlers[15] = close
    with pytest.raises(CaptureTargetUnavailableError, match="^win32_reference_stale$"):
        capture()
    assert frames[0].closes == 1 and native._active.latest is None
    assert [slot for slot, _ in native._context.calls] == [46, 14, 15]


def test_retiring_item_attempts_unsubscribe_after_pipeline_close_failure():
    native = native_shell()
    pointer, delegate = FakeCom(77), Mock()
    item = module.NativeItem(999, pointer, threading.Event(), delegate, C.c_int64(42), ())
    native._items[999] = item
    native.suspend_item = lambda _: (_ for _ in ()).throw(RuntimeError("stop failure"))
    with pytest.raises(CaptureBackendError, match="^win32_native_cleanup_failed$"):
        native.release_item(item)
    assert pointer.calls[0][0] == 9 and pointer.releases == 1
    assert item.released and item.closed.is_set() and not native._items
    delegate.release_owner.assert_called_once()


def cached_pipeline():
    native = native_shell()
    item = module.NativeItem(999, FakeCom(77), threading.Event(), Mock(), C.c_int64(42), ())
    geometry = (5, 6, 1, 2, True, False)
    native._active = module._Pipeline(item, FakeCom(20), FakeCom(21), 1, 2, False, 1, geometry)
    native._active.latest = module.NativeFrame(1, 2, 123400, 1, bytes([1, 2, 3, 255]) * 2)
    return native, item, geometry


def test_null_trygetnextframe_reuses_only_owned_frame_with_original_native_timestamp():
    native, item, geometry = cached_pipeline()
    pipeline = native._active
    cached = pipeline.latest
    returned = native.capture_item(item, width=1, height=2, cursor_capture=False, geometry=geometry)
    assert returned is cached and returned.captured_at_ns == 123400
    assert not native._device.calls and not native._context.calls
    assert not item.pointer.calls  # Neither new item nor a new native surface.
    native.suspend_item(item)
    assert pipeline.latest is None and native._active is None


def test_pipeline_requires_first_real_frame_before_null_frame_reuse():
    native, item, geometry = cached_pipeline()
    native._active.latest = None
    assert native.capture_item(item, width=1, height=2, cursor_capture=False, geometry=geometry) is None
    assert native._active.latest is None


def test_freshness_boundary_rejects_cached_frame_without_dropping_pipeline_or_original_stamp():
    native, item, geometry = cached_pipeline()
    pipeline = native._active
    cached = pipeline.latest
    with pytest.raises(CaptureFramePendingError, match="^win32_frame_not_newer$"):
        native.capture_item(item, width=1, height=2, cursor_capture=False, geometry=geometry, after_ns=123400)
    assert native._active is pipeline and pipeline.latest is cached
    assert native.capture_item(item, width=1, height=2, cursor_capture=False, geometry=geometry) is cached
    assert cached.captured_at_ns == 123400


@pytest.mark.parametrize("boundary,fresh", [(123399, True), (123400, False), (123401, False)])
def test_native_timestamp_is_checked_before_surface_and_gpu_readback(monkeypatch, boundary, fresh):
    native, item, geometry = cached_pipeline()
    pipeline = native._active
    frame, surface = FakeCom(40), FakeCom(41)
    count = [0]

    def next_frame(out):
        count[0] += 1
        if count[0] == 1:
            output_pointer(40)(out)

    pipeline.pool.handlers[7] = next_frame
    frame.handlers[8] = lambda out: C.memmove(out, C.byref(A.SizeInt32(1, 2)), 8)
    frame.handlers[7] = lambda out: C.cast(out, C.POINTER(C.c_int64)).__setitem__(0, 1234)
    frame.handlers[6] = output_pointer(41)
    native._read_texture = Mock(return_value=bytes([1, 2, 3, 255]) * 2)
    monkeypatch.setattr(A, "ComPointer", lambda pointer: {40: frame, 41: surface}[pointer.value])
    if fresh:
        acquired = native.capture_item(item, width=1, height=2, cursor_capture=False,
                                      geometry=geometry, after_ns=boundary)
        assert acquired.captured_at_ns == 123400
        native._read_texture.assert_called_once_with(surface, 1, 2, retry_until=ANY)
    else:
        with pytest.raises(CaptureFramePendingError, match="^win32_frame_not_newer$"):
            native.capture_item(item, width=1, height=2, cursor_capture=False,
                                geometry=geometry, after_ns=boundary)
        native._read_texture.assert_not_called()
        assert not any(slot == 6 for slot, _ in frame.calls)
    assert frame.closes == frame.releases == 1


def test_capture_error_discards_owned_static_cache():
    native, item, geometry = cached_pipeline()
    native._active.pool.handlers[7] = lambda *_: (_ for _ in ()).throw(A.HResultError(0x80004005))
    with pytest.raises(A.HResultError):
        native.capture_item(item, width=1, height=2, cursor_capture=False, geometry=geometry)
    assert native._active.latest is None


@pytest.mark.parametrize(("setting", "expected"), [(None, 1), ("hardware", 1), ("warp", 5)])
def test_window_capture_attempts_only_the_selected_d3d_driver(monkeypatch, setting, expected):
    if setting is None:
        monkeypatch.delenv("SCREPH_WGC_D3D_DRIVER", raising=False)
    else:
        monkeypatch.setenv("SCREPH_WGC_D3D_DRIVER", setting)
    native = native_shell()
    native._device = native._context = native._winrt_device = None
    create = Mock(return_value=C.c_int32(0x80004005).value)
    native._d3d11 = Mock(D3D11CreateDevice=create)
    with pytest.raises(CaptureBackendUnavailableError, match="^win32_d3d_unavailable$"):
        native._ensure_device()
    create.assert_called_once()
    assert create.call_args.args[:4] == (None, expected, None, A.D3D11_CREATE_DEVICE_BGRA_SUPPORT)


def test_unknown_d3d_driver_does_not_open_a_device(monkeypatch):
    monkeypatch.setenv("SCREPH_WGC_D3D_DRIVER", "automatic")
    native = native_shell()
    native._device = None
    native._d3d11 = Mock()
    with pytest.raises(CaptureBackendUnavailableError, match="^win32_d3d_driver_invalid$"):
        native._ensure_device()
    native._d3d11.D3D11CreateDevice.assert_not_called()


def test_partial_d3d_device_creation_failure_releases_every_returned_interface(monkeypatch):
    native = native_shell()
    native._device = native._context = native._winrt_device = None
    device, context = FakeCom(50), FakeCom(51)

    def create(*arguments):
        C.cast(arguments[-3], A.PPVOID)[0] = 50
        C.cast(arguments[-1], A.PPVOID)[0] = 51
        return C.c_int32(0x80004005).value

    native._d3d11 = Mock(D3D11CreateDevice=create)
    monkeypatch.setattr(A, "ComPointer", lambda pointer: {50: device, 51: context}[pointer.value])
    with pytest.raises(CaptureBackendUnavailableError, match="^win32_d3d_unavailable$"):
        native._ensure_device()
    assert device.releases == context.releases == 1
    assert native._device is native._context is native._winrt_device is None


def test_closed_object_close_is_idempotent_but_still_releases_native_reference():
    pointer = FakeCom(1)
    pointer.close_object = lambda: (_ for _ in ()).throw(A.HResultError(A.RO_E_CLOSED))
    module._release_closed_object(pointer)
    assert pointer.releases == 1


@pytest.mark.parametrize("geometry,cursor", [((50, 6, 1, 2, True, False), False),
                                             ((5, 6, 1, 2, True, False), True)])
def test_origin_or_cursor_change_cannot_reuse_previous_pipeline_cache(geometry, cursor):
    native, item, previous = cached_pipeline()
    old = native._active

    def restarted(selected, width, height, enabled, key):
        native._stop_pipeline()
        native._active = module._Pipeline(selected, FakeCom(30), FakeCom(31),
                                          width, height, enabled, 2, key)

    native._start_pipeline = restarted
    assert native.capture_item(item, width=1, height=2, cursor_capture=cursor, geometry=geometry) is None
    assert old.latest is None and native._active.latest is None
    assert native._active.geometry == geometry and native._active.generation == 2


def test_explicit_native_suspend_drops_cache_and_resources_without_releasing_item():
    native, item, geometry = cached_pipeline()
    pipeline = native._active
    native.suspend_capture()
    native.suspend_capture()
    assert pipeline.latest is None and native._active is None
    assert pipeline.session.closes == pipeline.pool.closes == 1
    assert item.pointer.releases == 0 and not item.delegate.release_owner.called


_NATIVE_QUALIFICATION = r'''
import ctypes as C
import json
import os
import time
import uuid
from screph_capture import win32_capture_abi as A
from screph_capture import win32_capture_native as leaf
from screph_capture.win32_window_connection import Win32WindowConnection
from screph_capture.contracts import CaptureFramePendingError, CaptureTargetUnavailableError
from screph_capture.window_contracts import WindowFrame

u = C.WinDLL("user32.dll", winmode=0x800)
g = C.WinDLL("gdi32.dll", winmode=0x800)
k = C.WinDLL("kernel32.dll", winmode=0x800)
p, v, i, d = C.POINTER, A.PVOID, A.INT, A.DWORD
WNDPROC = A.STDCALL(C.c_ssize_t, v, A.UINT, C.c_size_t, C.c_ssize_t)
class WindowClass(C.Structure):
    _fields_ = [("style", A.UINT), ("proc", WNDPROC), ("cls_extra", i), ("wnd_extra", i),
                ("instance", v), ("icon", v), ("cursor", v), ("background", v),
                ("menu", C.c_wchar_p), ("name", C.c_wchar_p)]
class Paint(C.Structure):
    _fields_ = [("dc", v), ("erase", A.BOOL), ("rect", A.Rect),
                ("restore", A.BOOL), ("update", A.BOOL), ("reserved", C.c_byte * 32)]
class BitmapHeader(C.Structure):
    _fields_ = [("size",d),("width",i),("height",i),("planes",C.c_uint16),("bits",C.c_uint16),
                ("compression",d),("image_size",d),("xppm",i),("yppm",i),("used",d),("important",d)]
class BitmapInfo(C.Structure):
    _fields_ = [("header",BitmapHeader),("color",d)]
class Blend(C.Structure):
    _fields_ = [("operation",C.c_ubyte),("flags",C.c_ubyte),("opacity",C.c_ubyte),("alpha",C.c_ubyte)]
bindings = [
    (k,"GetModuleHandleW",[C.c_wchar_p],v),
    (k,"QueryPerformanceCounter",[p(C.c_int64)],A.BOOL),
    (k,"QueryPerformanceFrequency",[p(C.c_int64)],A.BOOL),
    (u,"RegisterClassW",[p(WindowClass)],C.c_uint16),
    (u,"CreateWindowExW",[d,C.c_wchar_p,C.c_wchar_p,d,i,i,i,i,v,v,v,v],v),
    (u,"DefWindowProcW",[v,A.UINT,C.c_size_t,C.c_ssize_t],C.c_ssize_t),
    (u,"ShowWindow",[v,i],A.BOOL), (u,"UpdateWindow",[v],A.BOOL),
    (u,"BeginPaint",[v,p(Paint)],v), (u,"EndPaint",[v,p(Paint)],A.BOOL),
    (u,"GetClientRect",[v,p(A.Rect)],A.BOOL),
    (u,"FillRect",[v,p(A.Rect),v],i),
    (u,"InvalidateRect",[v,v,A.BOOL],A.BOOL),
    (u,"SetWindowPos",[v,v,i,i,i,i,A.UINT],A.BOOL),
    (u,"DestroyWindow",[v],A.BOOL),
    (u,"UnregisterClassW",[C.c_wchar_p,v],A.BOOL),
    (u,"UpdateLayeredWindow",[v,v,p(A.Point),p(A.Point),v,p(A.Point),d,p(Blend),d],A.BOOL),
    (g,"CreateSolidBrush",[d],v), (g,"DeleteObject",[v],A.BOOL),
    (g,"CreateCompatibleDC",[v],v), (g,"DeleteDC",[v],A.BOOL),
    (g,"SelectObject",[v,v],v),
    (g,"CreateDIBSection",[v,p(BitmapInfo),A.UINT,A.PPVOID,v,d],v),
]
for library,name,args,result in bindings:
    A.bind(library,name,args,result)
colors = {}
@WNDPROC
def window_proc(hwnd,message,wparam,lparam):
    if message == 0x000F:
        paint, rect = Paint(), A.Rect()
        dc = u.BeginPaint(hwnd,C.byref(paint))
        u.GetClientRect(hwnd,C.byref(rect))
        brush = g.CreateSolidBrush(colors.get(hwnd,0x000000FF))
        u.FillRect(dc,C.byref(rect),brush)
        g.DeleteObject(brush)
        u.EndPaint(hwnd,C.byref(paint))
        return 0
    return u.DefWindowProcW(hwnd,message,wparam,lparam)

instance = k.GetModuleHandleW(None)
class_name = "ScrephNativeCaptureFixture_" + uuid.uuid4().hex
definition = WindowClass(0,window_proc,0,0,instance,None,None,None,None,class_name)
assert u.RegisterClassW(C.byref(definition)), "Could not register owned native fixture"
windows = []
connection = None
bitmap = memory_dc = old_bitmap = None
try:
    def create(color,left,top):
        hwnd = u.CreateWindowExW(0,class_name,class_name,0x00CF0000,left,top,240,160,
                                 None,None,instance,None)
        assert hwnd, "Could not create owned native fixture"
        windows.append(hwnd)
        colors[hwnd] = color
        u.ShowWindow(hwnd,4)  # SW_SHOWNOACTIVATE; never focus a user's window.
        u.UpdateWindow(hwnd)
        return hwnd
    first = create(0x000000FF,30,40)
    other = create(0x00FF0000,400,40)
    connection = Win32WindowConnection(worker_process=True)
    # The native acquisition owner is deliberately allowed to claim only the
    # fixture's two HWNDs. No other application is captured or item-adopted.
    connection._native.client_windows = lambda: list(windows)
    infos = connection.enumerate_windows()
    assert len(infos) == 2 and all(row["process_id"] == os.getpid() for row in infos)
    references = {row["reference"]["native_id"]:row["reference"] for row in infos}
    saved = references[first]
    retained = connection._claims[first].item
    frequency, counter = C.c_int64(), C.c_int64()
    assert k.QueryPerformanceFrequency(C.byref(frequency))
    assert k.QueryPerformanceCounter(C.byref(counter))
    started_qpc_ns = counter.value * 1_000_000_000 // frequency.value
    def ready(reference):
        until = time.monotonic()+8
        while time.monotonic()<until:
            for hwnd in list(windows):
                u.InvalidateRect(hwnd,None,0)
                u.UpdateWindow(hwnd)
            try:
                result = connection.capture(reference,cursor_capture=False)
                WindowFrame.from_payload(*result)
                return result
            except CaptureFramePendingError:
                time.sleep(.025)
        raise AssertionError("Owned fixture did not supply a valid native frame within 8 seconds")
    before,pixels = ready(saved)
    center = ((before["height"]//2)*before["width"]+before["width"]//2)*4
    assert pixels[center:center+4] == bytes([0,0,255,255]), pixels[center:center+4]
    assert k.QueryPerformanceCounter(C.byref(counter))
    ended_qpc_ns = counter.value * 1_000_000_000 // frequency.value
    assert started_qpc_ns <= before["captured_at_ns"] <= ended_qpc_ns
    # WGC's static window stops generating fresh frames. Repeated deliveries
    # must use the last owned bytes and keep their ORIGINAL native timestamp.
    static_times = []
    until = time.monotonic()+.8
    while time.monotonic()<until:
        static_meta,static_pixels = connection.capture(saved,cursor_capture=False)
        WindowFrame.from_payload(static_meta,static_pixels)
        static_times.append(static_meta["captured_at_ns"])
        time.sleep(.025)
    assert len(static_times)>=10 and len(set(static_times[-10:])) == 1, static_times
    stopped_pipeline = connection._native._active
    connection.suspend_capture()
    assert connection._native._active is None and stopped_pipeline.latest is None
    assert connection._claims[first].item is retained and not retained.released
    resumed,resumed_pixels = ready(saved)
    assert connection._claims[first].item is retained
    assert resumed["captured_at_ns"] > static_times[-1]
    # A blue owned occluder covers the red client. WGC must still read the
    # retained red item, rather than screen pixels at its DWM coordinates.
    assert u.SetWindowPos(other,-1,30,40,240,160,0x10)
    occluded,pixels = ready(saved)
    center = ((occluded["height"]//2)*occluded["width"]+occluded["width"]//2)*4
    assert pixels[center:center+4] == bytes([0,0,255,255]), pixels[center:center+4]
    assert u.SetWindowPos(first,None,-20,70,280,190,0x14)
    resized,pixels = ready(saved)
    assert resized["window"]["reference"] == saved
    assert resized["window"]["geometry_revision"] > before["window"]["geometry_revision"]
    assert (resized["width"],resized["height"]) != (before["width"],before["height"])
    assert connection._claims[first].item is retained
    # An earlier metadata resolve can already update the claim geometry. The
    # active pipeline's full origin key must independently reject its old cache.
    old_pipeline = connection._native._active
    previous_time = resized["captured_at_ns"]
    assert old_pipeline.latest is not None
    assert u.SetWindowPos(first,None,60,120,0,0,0x15)  # move without changing size
    connection.resolve(saved)
    moved,moved_pixels = ready(saved)
    assert old_pipeline.latest is None
    assert connection._claims[first].item is retained
    assert moved["captured_at_ns"] > previous_time
    assert (moved["width"],moved["height"]) == (resized["width"],resized["height"])
    assert moved["window"]["rect"] != resized["window"]["rect"]
    # Switch pipelines; destruction must still revoke the now-inactive claim.
    ready(references[other])
    assert not retained.released and not retained.closed.is_set()
    assert u.DestroyWindow(first)
    windows.remove(first)
    until = time.monotonic()+3
    while True:
        try:
            connection.resolve(saved)
        except CaptureTargetUnavailableError:
            break
        assert time.monotonic()<until, "Inactive destroyed fixture claim remained live"
        time.sleep(.01)
    assert retained.released
    try:
        connection.capture(saved,cursor_capture=False)
    except CaptureTargetUnavailableError:
        pass
    else:
        raise AssertionError("A dead retained item was silently replaced")
    # Real requested cursor option is set and checked on native session2.
    until = time.monotonic()+8
    while True:
        try:
            cursor_meta,cursor_pixels = connection.capture(references[other],cursor_capture=True)
            WindowFrame.from_payload(cursor_meta,cursor_pixels)
            break
        except CaptureFramePendingError:
            assert time.monotonic()<until
            u.InvalidateRect(other,None,0)
            u.UpdateWindow(other)
            time.sleep(.025)
    # A top-down per-pixel-alpha DIB provides native alpha evidence. This is
    # also an owned window; the worker never reads another application's frame.
    alpha_window = u.CreateWindowExW(0x00080000,class_name,class_name,0x80000000,650,40,64,32,
                                     None,None,instance,None)
    assert alpha_window
    windows.append(alpha_window)
    bitmap_info = BitmapInfo(BitmapHeader(40,64,-32,1,32,0,64*32*4,0,0,0,0),0)
    bits = v()
    bitmap = g.CreateDIBSection(None,C.byref(bitmap_info),0,C.byref(bits),None,0)
    assert bitmap and bits
    pattern = bytes([0,0,128,128])*(64*32)
    C.memmove(bits,pattern,len(pattern))
    memory_dc = g.CreateCompatibleDC(None)
    assert memory_dc
    old_bitmap = g.SelectObject(memory_dc,bitmap)
    destination,size,source = A.Point(650,40),A.Point(64,32),A.Point(0,0)
    blend = Blend(0,0,255,1)
    assert u.UpdateLayeredWindow(alpha_window,None,C.byref(destination),C.byref(size),memory_dc,
                                 C.byref(source),0,C.byref(blend),2)
    u.ShowWindow(alpha_window,4)
    alpha_reference = next(row["reference"] for row in connection.enumerate_windows()
                           if row["reference"]["native_id"] == alpha_window)
    original_conversion = leaf.straight_bgra
    native_alpha = []
    def observed_conversion(pixels):
        native_alpha.append(pixels[(len(pixels)//8)*4:(len(pixels)//8)*4+4])
        return original_conversion(pixels)
    leaf.straight_bgra = observed_conversion
    try:
        alpha_meta,alpha_pixels = ready(alpha_reference)
    finally:
        leaf.straight_bgra = original_conversion
    center = ((alpha_meta["height"]//2)*alpha_meta["width"]+alpha_meta["width"]//2)*4
    assert native_alpha[-1] == bytes([0,0,128,128]), native_alpha[-1]
    assert alpha_pixels[center:center+4] == bytes([0,0,255,128]), alpha_pixels[center:center+4]
    connection.close()
    assert connection._native._closed and not connection._native._items
    assert connection._native._active is None and not connection._native._apartment
    connection = None
    print(json.dumps({"qualified":True,"checks":["retained_item","bgra8","qpc_timestamp",
        "static_native_timestamp","suspend_resume_same_item","occlusion","resize","move_after_resolve","inactive_destroy",
        "cursor_option","premultiplied_alpha","cleanup"]}))
finally:
    if connection is not None:
        connection.close()
    for hwnd in windows:
        u.DestroyWindow(hwnd)
    if old_bitmap and memory_dc:
        g.SelectObject(memory_dc,old_bitmap)
    if bitmap:
        g.DeleteObject(bitmap)
    if memory_dc:
        g.DeleteDC(memory_dc)
    u.UnregisterClassW(class_name,instance)
'''


def test_opt_in_native_own_window_retained_item_occlusion_resize_qpc_destroy_cursor_and_cleanup():
    if sys.platform != "win32" or os.environ.get("SCREPH_TEST_WGC") != "1":
        pytest.skip("Explicit own-window Windows WGC qualification requires SCREPH_TEST_WGC=1")
    result = subprocess.run([sys.executable, "-c", _NATIVE_QUALIFICATION],
                            capture_output=True, text=True, timeout=45)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["qualified"] is True and len(report["checks"]) == 12
