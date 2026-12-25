"""Worker-owned Windows references, independent item lifetime and frame evidence."""

from dataclasses import dataclass, replace
import re
import subprocess
import sys
import threading

import pytest

from screph_capture import win32_window_connection as module
from screph_capture.contracts import (
    CaptureBackendError, CaptureBackendUnavailableError, CaptureFramePendingError,
    CaptureTargetUnavailableError,
)
from screph_capture.win32_capture_native import NativeFrame, NativeWindow
from screph_capture.window_contracts import WindowFrame, WindowInfo


@dataclass
class Item:
    hwnd: int
    closed: bool = False
    released: bool = False


class Native:
    def __init__(self):
        self.windows = {
            1: NativeWindow(100, 101, "one", "fixture", True, False, -30, 40, 2, 1),
            2: NativeWindow(200, 201, "two", "fixture", True, False, 30, -40, 2, 1),
        }
        self.order = [1, 2]
        self.active = 1
        self.items = {}
        self.calls = []
        self.hooks = {}
        self.pipeline = None
        self.generation = 0
        self.closed = False
        self.frame = None
        self.pending_once = False
        self.waits = []

    def hook(self, operation):
        callback = self.hooks.pop(operation, None)
        if callback is not None:
            callback()

    def pump_events(self):
        self.hook("pump")

    def client_windows(self):
        return list(self.order)

    def active_window(self):
        return self.active

    def window_info(self, hwnd):
        self.hook("window_info")
        if hwnd not in self.windows:
            raise module.failure(CaptureTargetUnavailableError, "win32_window_unavailable")
        return self.windows[hwnd]

    def create_item(self, hwnd, snapshot):
        self.calls.append(("create", hwnd))
        self.hook("create")
        item = Item(hwnd)
        self.items[hwnd] = item
        return item

    def item_closed(self, item):
        return item.closed or item.released

    def assert_item(self, item):
        if self.item_closed(item):
            raise module.failure(CaptureTargetUnavailableError, "win32_reference_stale")

    def release_item(self, item):
        self.calls.append(("release", item))
        self.suspend_item(item)
        self.hook("release")
        item.released = True

    def suspend_item(self, item):
        if self.pipeline is not None and self.pipeline[0] is item:
            self.calls.append(("stop", item))
            self.pipeline = None

    def capture_item(self, item, *, width, height, cursor_capture, geometry, after_ns=0, wait_ms=0):
        self.calls.append(("capture", item, width, height, cursor_capture))
        self.waits.append(wait_ms)
        self.hook("capture")
        self.assert_item(item)
        key = (item, width, height, cursor_capture, geometry)
        if self.pipeline != key:
            self.generation += 1
            self.pipeline = key
        if self.pending_once:
            self.pending_once = False
            return None
        return self.frame or NativeFrame(width, height, 123400, self.generation,
                                         bytes([10, 20, 30, 255]) * width * height)

    def suspend_capture(self):
        self.calls.append(("suspend",))
        self.pipeline = None

    def close(self):
        self.calls.append(("close",))
        self.hook("close")
        self.closed = True


@pytest.fixture
def owner():
    native = Native()
    connection = module.Win32WindowConnection(worker_process=True, _native=native)
    yield connection, native
    connection.close()


def reference(connection, hwnd=1):
    return next(row["reference"] for row in connection.enumerate_windows()
                if row["reference"]["native_id"] == hwnd)


@pytest.mark.parametrize("code", ["win32_frame_not_newer", "win32_frame_incomplete"])
def test_freshness_pending_preserves_the_same_claim_and_native_pipeline(owner, code):
    connection, native = owner
    selected = reference(connection)
    connection.capture(selected, cursor_capture=False)
    pipeline = native.pipeline

    def stale(item, *, width, height, cursor_capture, geometry, after_ns, wait_ms):
        assert after_ns == 123400 and wait_ms == 0
        raise module.failure(CaptureFramePendingError, code)

    native.capture_item = stale
    with pytest.raises(CaptureFramePendingError, match=f"^{code}$"):
        connection.capture(selected, cursor_capture=False, after_ns=123400)
    assert native.pipeline is pipeline
    assert connection.resolve(selected)["reference"] == selected


def test_import_is_qt_free_and_does_not_load_native_libraries():
    script = r'''
import ctypes as C
import sys
def forbidden(*a, **k):
    raise AssertionError("native library loaded during import")
C.CDLL = forbidden
if hasattr(C, "WinDLL"):
    C.WinDLL = forbidden
from screph_capture.win32_window_connection import Win32WindowConnection
assert not any(name.startswith(("PySide6", "PyQt", "comtypes")) for name in sys.modules)
'''
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("flag", [False, None, 1, "true"])
def test_worker_marker_is_required_before_loading_native(monkeypatch, flag):
    monkeypatch.setattr(module, "NativeWin32", lambda: pytest.fail("Native owner must not be loaded"))
    with pytest.raises(CaptureBackendUnavailableError) as error:
        module.Win32WindowConnection(worker_process=flag)
    assert str(error.value) == error.value.code == "win32_worker_required"


def test_listing_mints_retained_items_without_starting_capture_and_reuses_tokens(owner):
    connection, native = owner
    rows = connection.enumerate_windows()
    assert re.fullmatch(r"[0-9a-f]{32}", connection.authority)
    assert all(WindowInfo.from_dict(row).reference.provider == "win32" for row in rows)
    assert native.calls == [("create", 1), ("create", 2)]
    assert connection.enumerate_windows() == rows
    assert connection.foreground_window() == rows[0]
    assert native.pipeline is None


def test_excluded_and_unknown_process_does_not_mint_an_item(owner):
    connection, native = owner
    native.windows[2] = replace(native.windows[2], process_id=0)
    assert connection.enumerate_windows(100) == []
    assert connection.foreground_window(100) is None
    assert native.calls == []


@pytest.mark.parametrize("excluded", [-1, True, 2**32, "100"])
def test_exclude_process_identifier_is_strict(owner, excluded):
    connection, native = owner
    with pytest.raises(CaptureTargetUnavailableError, match="^win32_reference_invalid$"):
        connection.enumerate_windows(excluded)
    assert not native.calls


def test_zero_process_exclusion_matches_the_shared_uint32_protocol(owner):
    connection, native = owner
    native.windows[2] = replace(native.windows[2], process_id=0)
    rows = connection.enumerate_windows(0)
    assert [row["process_id"] for row in rows] == [100]
    assert native.calls == [("create", 1)]


def test_labels_and_geometry_use_exact_shared_wire_contract(owner):
    connection, native = owner
    native.windows[1] = replace(native.windows[1], title="\0" + "界" * 300, class_name="x\0y")
    info = connection.enumerate_windows()[0]
    WindowInfo.from_dict(info)
    assert len(info["title"].encode("utf-8")) <= 512
    assert info["class_name"] == "xy"
    assert info["rect"] == {"left": -30, "top": 40, "width": 2, "height": 1}


@pytest.mark.parametrize("mutation", [
    lambda ref: {**ref, "extra": 1},
    lambda ref: {**ref, "provider": "x11"},
    lambda ref: {**ref, "native_id": True},
    lambda ref: {**ref, "native_id": 2**64},
    lambda ref: {**ref, "authority": "A" * 32},
    lambda ref: {**ref, "token": "0" * 31},
])
def test_malformed_references_are_rejected_without_capture(owner, mutation):
    connection, native = owner
    saved = reference(connection)
    with pytest.raises(CaptureTargetUnavailableError, match="^win32_reference_invalid$"):
        connection.capture(mutation(saved), cursor_capture=False)
    assert not any(call[0] == "capture" for call in native.calls)


def test_serialization_and_native_id_do_not_grant_another_epoch_authority(owner):
    connection, native = owner
    saved = reference(connection)
    other = module.Win32WindowConnection(worker_process=True, _native=Native())
    try:
        reference(other)
        with pytest.raises(CaptureTargetUnavailableError, match="^win32_reference_stale$"):
            other.resolve(saved)
        with pytest.raises(CaptureTargetUnavailableError, match="^win32_reference_stale$"):
            connection.resolve({**saved, "token": "0" * 32})
    finally:
        other.close()


def test_item_is_session_authority_when_switching_and_restarting(owner):
    connection, native = owner
    one, two = [row["reference"] for row in connection.enumerate_windows()]
    original = native.items[1]
    first, pixels = connection.capture(one, cursor_capture=False)
    first_generation = native.generation
    WindowFrame.from_payload(first, pixels)
    connection.capture(two, cursor_capture=True)
    last, _ = connection.capture(one, cursor_capture=True)
    assert native.items[1] is original and not original.released
    assert [call for call in native.calls if call[0] == "create"] == [("create", 1), ("create", 2)]
    assert [call[1] for call in native.calls if call[0] == "capture"] == [original, native.items[2], original]
    assert last["window"]["reference"] == one
    assert native.generation > first_generation
    assert last["window"] == first["window"]
    assert last["captured_at_ns"] == 123400  # Native capture time survives unchanged.


def test_initial_frame_pending_keeps_first_native_pipeline_running(owner):
    connection, native = owner
    saved = reference(connection)
    native.pending_once = True
    with pytest.raises(CaptureFramePendingError, match="^win32_frame_pending$"):
        connection.capture(saved, cursor_capture=False)
    assert native.pipeline is not None and native.generation == 1
    frame, pixels = connection.capture(saved, cursor_capture=False)
    WindowFrame.from_payload(frame, pixels)
    assert native.generation == 1 and native.calls.count(("create", 1)) == 1


def test_explicit_suspend_stops_acquisition_but_retains_references_and_items(owner):
    connection, native = owner
    saved = reference(connection)
    original = native.items[1]
    first, _ = connection.capture(saved, cursor_capture=False)
    first_generation = native.generation
    connection.suspend_capture()
    connection.suspend_capture()
    assert native.pipeline is None and not original.released
    assert connection.resolve(saved) == first["window"]
    later, _ = connection.capture(saved, cursor_capture=False)
    assert native.generation > first_generation
    assert later["window"] == first["window"]
    assert native.items[1] is original and native.calls.count(("create", 1)) == 1


def test_cursor_pipeline_restart_preserves_current_window_geometry(owner):
    connection, native = owner
    saved = reference(connection)
    first, pixels = connection.capture(saved, cursor_capture=False)
    WindowFrame.from_payload(first, pixels)
    first_generation = native.generation
    with_cursor, pixels = connection.capture(saved, cursor_capture=True)
    WindowFrame.from_payload(with_cursor, pixels)
    assert native.generation > first_generation
    assert with_cursor["window"] == first["window"] == connection.resolve(saved)


def test_closed_notification_survives_inactive_pipeline_and_hwnd_reuse(owner):
    connection, native = owner
    one, two = [row["reference"] for row in connection.enumerate_windows()]
    connection.capture(one, cursor_capture=False)
    connection.capture(two, cursor_capture=False)
    old = native.items[1]
    old.closed = True
    # Numeric handle, process, thread, class and geometry are all reused.
    replacement = next(row["reference"] for row in connection.enumerate_windows()
                       if row["reference"]["native_id"] == 1)
    assert replacement["token"] != one["token"]
    assert old.released and native.items[1] is not old
    with pytest.raises(CaptureTargetUnavailableError, match="^win32_reference_stale$"):
        connection.capture(one, cursor_capture=False)
    connection.capture(replacement, cursor_capture=False)


def test_closed_during_native_frame_rejects_and_releases_claim(owner):
    connection, native = owner
    saved = reference(connection)
    original = native.items[1]
    native.hooks["capture"] = lambda: setattr(original, "closed", True)
    with pytest.raises(CaptureTargetUnavailableError, match="^win32_reference_stale$"):
        connection.capture(saved, cursor_capture=False)
    assert original.released
    assert [call for call in native.calls if call[0] == "create"] == [("create", 1), ("create", 2)]


def test_capture_failure_never_reacquires_item_from_hwnd(owner):
    connection, native = owner
    saved = reference(connection)
    original = native.items[1]
    native.hooks["capture"] = lambda: (_ for _ in ()).throw(RuntimeError("private failure"))
    with pytest.raises(CaptureBackendError, match="^win32_native_failed$"):
        connection.capture(saved, cursor_capture=False)
    assert native.items[1] is original
    connection.capture(saved, cursor_capture=False)
    assert native.calls.count(("create", 1)) == 1


def test_window_identity_hint_change_disproves_claim_without_adopting_replacement(owner):
    connection, native = owner
    saved = reference(connection)
    original = native.items[1]
    native.windows[1] = replace(native.windows[1], thread_id=909)
    with pytest.raises(CaptureTargetUnavailableError, match="^win32_reference_stale$"):
        connection.resolve(saved)
    assert original.released and native.calls.count(("create", 1)) == 1


def test_dwm_size_or_origin_transition_discards_native_frame_and_keeps_claim(owner):
    connection, native = owner
    saved = reference(connection)
    native.hooks["capture"] = lambda: native.windows.__setitem__(1, replace(native.windows[1], left=-99))
    with pytest.raises(CaptureFramePendingError, match="^win32_frame_generation_changed$"):
        connection.capture(saved, cursor_capture=False)
    assert native.pipeline is None
    after, pixels = connection.capture(saved, cursor_capture=False)
    WindowFrame.from_payload(after, pixels)
    assert after["window"]["rect"]["left"] == -99
    assert after["window"]["geometry_revision"] == 2


def test_minimized_capture_stops_only_pipeline_and_retains_native_item(owner):
    connection, native = owner
    saved = reference(connection)
    original = native.items[1]
    connection.capture(saved, cursor_capture=False)
    native.windows[1] = replace(native.windows[1], minimized=True)
    with pytest.raises(CaptureFramePendingError, match="^win32_frame_pending$"):
        connection.capture(saved, cursor_capture=False)
    assert native.pipeline is None and not original.released
    assert connection.resolve(saved)["minimized"]
    native.windows[1] = replace(native.windows[1], minimized=False)
    assert connection.capture(saved, cursor_capture=False)[0]["window"]["reference"] == saved
    assert native.calls.count(("create", 1)) == 1


@pytest.mark.parametrize("changes,code", [
    ({"width": 3}, "win32_frame_generation_changed"),
    ({"width": True}, "win32_frame_generation_changed"),
    ({"pixels": b"short"}, "win32_pixel_buffer_invalid"),
    ({"pixels": bytearray(8)}, "win32_pixel_buffer_invalid"),
    ({"pixel_format": "rgba8"}, "win32_pixel_format_unsupported"),
    ({"captured_at_ns": 0}, "win32_timestamp_invalid"),
    ({"captured_at_ns": True}, "win32_timestamp_invalid"),
    ({"captured_at_ns": 2**63}, "win32_timestamp_invalid"),
    ({"generation": 0}, "win32_timestamp_invalid"),
])
def test_invalid_native_frame_never_advances_public_sequence(owner, changes, code):
    connection, native = owner
    saved = reference(connection)
    native.frame = replace(NativeFrame(2, 1, 100, 1, b"\0" * 8), **changes)
    with pytest.raises(CaptureBackendError) as error:
        connection.capture(saved, cursor_capture=False)
    assert str(error.value) == error.value.code == code
    assert connection._sequence == 0


def test_claim_table_is_bounded_without_evicting_existing_authority(owner, monkeypatch):
    connection, native = owner
    monkeypatch.setattr(module, "MAX_WINDOWS", 1)
    native.order = [1]
    saved = reference(connection)
    native.active = 2
    with pytest.raises(CaptureBackendError, match="^win32_claim_limit_exceeded$"):
        connection.foreground_window()
    assert connection.resolve(saved)["reference"] == saved
    assert native.calls == [("create", 1)]


def test_cleanup_attempts_all_items_and_native_owner_after_failure(owner):
    connection, native = owner
    connection.enumerate_windows()
    native.hooks["release"] = lambda: (_ for _ in ()).throw(RuntimeError("private cleanup"))
    with pytest.raises(CaptureBackendError, match="^win32_native_cleanup_failed$"):
        connection.close()
    assert [call[1].hwnd for call in native.calls if call[0] == "release"] == [1, 2]
    assert native.closed
    connection.close()
    assert native.calls.count(("close",)) == 1
    with pytest.raises(CaptureTargetUnavailableError, match="^win32_connection_closed$"):
        connection.enumerate_windows()


def test_owner_thread_affinity_blocks_all_native_calls(owner):
    connection, native = owner
    errors = []

    def other_thread():
        for operation in (connection.enumerate_windows, connection.close):
            try:
                operation()
            except Exception as error:
                errors.append(error)

    thread = threading.Thread(target=other_thread)
    thread.start()
    thread.join(timeout=2)
    assert len(errors) == 2
    assert all(error.code == "win32_worker_thread_required" for error in errors)
    assert native.calls == []
