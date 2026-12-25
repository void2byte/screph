"""Worker-native claims, snapshots and teardown; desktop actuation is opt-in."""

import ctypes as C
import itertools
import json
import os
import select
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from screph_capture import x11_connection as module
from screph_capture.contracts import (
    CaptureBackendError, CaptureBackendUnavailableError, CaptureFramePendingError,
    CaptureTargetUnavailableError,
)
from screph_capture.window_contracts import WindowFrame, WindowInfo
from screph_capture.x11_pixels import CursorImage, XImageLayout


class FakeNative:
    def __init__(self):
        self.windows = {1: module._NativeWindow(100, "first", "Client", True, False, -20, 10, 2, 1)}
        self.listed = [1]
        self.active = 1
        self.events = []
        self.calls = []
        self.hooks = {}
        self.pixmaps = {}
        self.backings = {1}
        self._root = 999999
        self.parents = {1: self._root}
        self.next_pixmap = 1000
        self.grabbed = False
        self.closed = False
        self.watched = {}  # DAMAGE object -> window
        self.animated = True  # the client draws again as soon as its drawing is watched
        self.cursor = CursorImage(-20, 10, 1, 1, 0, 0, (0xFFFFFFFF,))

    def _record(self, name, *args):
        self.calls.append((name, *args))
        hook = self.hooks.pop(name, None)
        if hook:
            hook()

    def client_windows(self):
        self._record("client_windows")
        return list(self.listed)

    def active_window(self):
        self._record("active_window")
        return self.active

    def select_window(self, window):
        self._record("select", window)
        if window not in self.windows:
            raise module._NativeProtocolError(3, window)

    def window_info(self, window):
        assert not self.grabbed, "Full property/PID reads must be outside the server grab"
        self._record("info", window)
        if window not in self.windows:
            raise module._NativeProtocolError(3, window)
        return self.windows[window]

    def draw(self, window=1):
        self.events.append(module._NativeEvent("draw", window, drawn_at_ns=module.time.monotonic_ns()))

    def watch_drawing(self, window):
        self._record("watch", window)
        damage = 7000 + window
        self.watched[damage] = window
        self.draw(window)  # the server reports the present contents first
        return damage

    def rearm_drawing(self, damage):
        self._record("rearm", damage)
        if self.animated:
            self.draw(self.watched[damage])

    def stop_watching(self, damage):
        self._record("unwatch", damage)
        if self.watched.pop(damage) not in self.windows:
            raise module._NativeProtocolError(152, damage)

    def wait_events(self, timeout):
        self._record("wait", timeout)
        self.draw()

    def redirect(self, window):
        assert not self.grabbed
        self._record("redirect", window)
        self.backings.add(window)

    def unredirect(self, window):
        self._record("unredirect", window)
        self.backings.discard(window)

    def shared_image(self, pixmap, snapshot, frames):
        self._record("shared_image", pixmap)
        return None

    def geometry(self, window, previous=None):
        self._record("geometry", window)
        if window not in self.windows:
            raise module._NativeProtocolError(3, window)
        return self.windows[window]

    def drain_events(self):
        assert not self.grabbed, "No blocking event I/O under the server grab"
        self._record("drain")
        events, self.events = self.events, []
        return events

    def drain_queued_events(self):
        assert self.grabbed
        self._record("drain_queued")
        events, self.events = self.events, []
        return events

    def grab(self):
        self._record("grab")
        self.grabbed = True

    def ungrab(self):
        self._record("ungrab")
        self.grabbed = False

    def sync(self):
        assert not self.grabbed
        self._record("sync")

    def _pixmap(self, snapshot):
        self.next_pixmap += 1
        self.pixmaps[self.next_pixmap] = snapshot
        return self.next_pixmap

    def _name_existing_pixmap(self, window):
        self._record("name", window)
        if window not in self.backings:
            return None
        return self._pixmap(self.windows[window])

    def validate_backing(self, pixmap, snapshot):
        self._record("validate_backing", pixmap)
        if self.pixmaps[pixmap].geometry != snapshot.geometry:
            raise module._NativeProtocolError(8, pixmap)

    def _parent(self, window):
        self._record("parent", window)
        return self.parents.get(window, self._root)

    def _projection(self, client, provider):
        self._record("projection", client, provider)
        selected, ancestor = self.windows[client], self.windows[provider]
        return selected.left - ancestor.left, selected.top - ancestor.top

    def acquire_backing(self, client, snapshot):
        return module._NativeX11.acquire_backing(self, client, snapshot)

    def copy_snapshot(self, backing, snapshot):
        assert self.grabbed
        self._record("copy", backing.pixmap, backing.source_x, backing.source_y, backing.surface.depth)
        self.validate_backing(backing.pixmap, backing.surface)
        return self._pixmap(replace(backing.surface, width=snapshot.width, height=snapshot.height))

    def image(self, pixmap, snapshot):
        assert not self.grabbed, "Large image replies must not block the grabbed server"
        self._record("image", pixmap)
        captured = self.pixmaps[pixmap]
        description = XImageLayout(captured.width, captured.height, 32, captured.width * 4,
                                    0, 0xFF0000, 0xFF00, 0xFF, captured.depth,
                                    0xFF000000 if captured.depth == 32 else 0, captured.depth == 32)
        sample = bytes([16, 32, 64, 128]) if captured.depth == 32 else bytes([1, 2, 3, 0])
        return description, sample * (captured.width * captured.height)

    def cursor_image(self):
        assert not self.grabbed
        self._record("cursor")
        if self.cursor is None:
            raise module._failure(CaptureBackendUnavailableError, "x11_cursor_unavailable")
        return self.cursor

    def free_pixmap(self, pixmap):
        self._record("free", pixmap)
        self.pixmaps.pop(pixmap, None)

    def close(self):
        self._record("close")
        self.closed = True
        self.pixmaps.clear()


@pytest.fixture
def owner(monkeypatch):
    # Windows counts monotonic time in 15 ms steps; the X server's clock and Linux do not.
    ticks = itertools.count(time.monotonic_ns(), 1_000_000)
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic_ns=lambda: next(ticks), monotonic=time.monotonic,
                                                        sleep=time.sleep))
    native = FakeNative()
    connection = module.X11WindowConnection(worker_process=True, _native=native)
    yield connection, native
    if not connection._closed:
        connection.close()


def reference(connection):
    return connection.enumerate_windows()[0]["reference"]


def test_worker_gate_rejects_before_loading_native_library(monkeypatch):
    factory = Mock(side_effect=AssertionError("Native library must not load"))
    monkeypatch.setattr(module, "_NativeX11", factory)
    with pytest.raises(CaptureBackendUnavailableError, match="x11_worker_required"):
        module.X11WindowConnection()
    factory.assert_not_called()


def test_leaf_import_does_not_load_qt_or_native_libraries():
    code = ("import sys; from screph_capture import x11_connection; "
            "assert not any(n.startswith(('PySide6','PyQt','win32')) for n in sys.modules)")
    subprocess.run([sys.executable, "-c", code], check=True, timeout=10)


def test_authority_is_available_without_any_windows(owner):
    connection, native = owner
    native.listed = []
    assert connection.enumerate_windows() == []
    assert len(connection.authority) == 32
    assert connection.authority == connection.authority.lower()


def test_enumeration_and_foreground_share_claim_and_bound_utf8_labels(owner):
    connection, native = owner
    native.windows[1] = replace(native.windows[1], title="é" * 1000 + "\x00", class_name="a\x00b")
    info = connection.enumerate_windows()[0]
    WindowInfo.from_dict(info)
    assert len(info["title"].encode("utf-8")) == 512
    assert info["class_name"] == "ab"
    assert connection.foreground_window()["reference"] == info["reference"]
    assert len([call for call in native.calls if call[0] == "select"]) == 1


def test_explicit_process_exclusion_requires_verified_different_pid(owner):
    connection, native = owner
    native.windows[2] = replace(native.windows[1], process_id=0)
    native.windows[3] = replace(native.windows[1], process_id=200)
    native.listed = [1, 2, 3]
    assert [info["process_id"] for info in connection.enumerate_windows()] == [100, 0, 200]
    assert [info["process_id"] for info in connection.enumerate_windows(exclude_process_id=100)] == [200]
    native.active = 2
    assert connection.foreground_window(exclude_process_id=100) is None


@pytest.mark.parametrize("change", [
    {"authority": "f" * 32}, {"token": "f" * 32}, {"native_id": 2},
])
def test_stale_reference_never_adopts_another_window(owner, change):
    connection, native = owner
    saved = {**reference(connection), **change}
    calls = len(native.calls)
    with pytest.raises(CaptureTargetUnavailableError, match="x11_reference_stale"):
        connection.resolve(saved)
    assert not any(call[0] in ("select", "info", "redirect") for call in native.calls[calls:])


@pytest.mark.parametrize("change", [
    {"provider": "win32"}, {"native_id": True}, {"native_id": 0}, {"native_id": 1 << 32},
    {"authority": "A" * 32}, {"token": "no"}, {"extra": 1},
])
def test_malformed_reference_has_finite_error(owner, change):
    connection, _ = owner
    with pytest.raises(CaptureTargetUnavailableError, match="x11_reference_invalid"):
        connection.resolve({**reference(connection), **change})


def test_destroy_and_reuse_mints_a_new_token_only_on_fresh_enumeration(owner):
    connection, native = owner
    saved = reference(connection)
    native.events.append(module._NativeEvent("destroy", 1, True))
    native.windows[1] = replace(native.windows[1], title="replacement", process_id=999)
    with pytest.raises(CaptureTargetUnavailableError, match="x11_reference_stale"):
        connection.resolve(saved)
    current = reference(connection)
    assert current["authority"] == saved["authority"]
    assert current["native_id"] == saved["native_id"]
    assert current["token"] != saved["token"]


def test_destroy_during_read_discards_reused_xid_metadata(owner):
    connection, native = owner
    saved = reference(connection)

    def reuse():
        native.events.append(module._NativeEvent("destroy", 1, True))
        native.windows[1] = replace(native.windows[1], process_id=999)

    native.hooks["info"] = reuse
    with pytest.raises(CaptureTargetUnavailableError, match="x11_reference_stale"):
        connection.resolve(saved)
    assert reference(connection)["token"] != saved["token"]


def test_destroy_at_grab_boundary_does_not_redirect_replacement(owner):
    connection, native = owner
    saved = reference(connection)
    native.hooks["grab"] = lambda: native.events.append(module._NativeEvent("destroy", 1, True))
    with pytest.raises(CaptureTargetUnavailableError, match="x11_reference_stale"):
        connection.capture(saved, cursor_capture=False)
    assert not any(call[0] in ("redirect", "name", "copy") for call in native.calls)
    assert not native.grabbed


def test_badwindow_retires_only_that_claim(owner):
    connection, native = owner
    native.windows[2] = replace(native.windows[1], process_id=200)
    native.listed = [1, 2]
    first, second = [info["reference"] for info in connection.enumerate_windows()]
    del native.windows[1]
    with pytest.raises(CaptureTargetUnavailableError, match="x11_window_unavailable"):
        connection.resolve(first)
    assert connection.resolve(second)["process_id"] == 200
    assert first["token"] != reference(connection)["token"]


def test_capture_returns_geometry_bound_nested_frame_and_owned_pixels(owner):
    connection, native = owner
    saved = reference(connection)
    metadata, pixels = connection.capture(saved, cursor_capture=False)
    frame = WindowFrame.from_payload(metadata, pixels)
    assert frame.window.reference.to_dict() == saved
    assert (frame.window.rect.left, frame.window.rect.top) == (-20, 10)
    assert pixels == bytes([1, 2, 3, 255]) * 2
    names = [call[0] for call in native.calls]
    assert names.index("grab") < names.index("drain_queued") < names.index("copy") < names.index("ungrab")
    assert names.index("ungrab") < names.index("sync") < names.index("image")
    assert names.index("watch") < names.index("grab")
    assert names.index("name") < names.index("validate_backing") < names.index("copy")
    assert native.pixmaps == {}  # Both the named handle and snapshot are frame-local.


def test_frame_time_is_the_clients_drawing_and_an_unchanged_window_keeps_it(owner):
    connection, native = owner
    saved = reference(connection)
    native.animated = False
    first, _ = connection.capture(saved, cursor_capture=False)
    again, _ = connection.capture(saved, cursor_capture=False)
    assert again["captured_at_ns"] == first["captured_at_ns"] and again["sequence"] == first["sequence"] + 1
    boundary = module.time.monotonic_ns()
    images = [call[0] for call in native.calls].count("image")
    with pytest.raises(CaptureFramePendingError, match="^x11_frame_not_newer$"):
        connection.capture(saved, cursor_capture=False, after_ns=boundary)
    assert [call[0] for call in native.calls].count("image") == images  # refused before any pixels are read
    assert not native.pixmaps
    native.draw()
    newer, _ = connection.capture(saved, cursor_capture=False, after_ns=boundary)
    assert newer["captured_at_ns"] > boundary


def test_frame_wait_returns_with_the_next_drawing(owner):
    connection, native = owner
    saved = reference(connection)
    native.animated = False
    connection.capture(saved, cursor_capture=False)
    boundary = module.time.monotonic_ns()
    metadata, _ = connection.capture(saved, cursor_capture=False, after_ns=boundary, wait_ms=1000)
    assert metadata["captured_at_ns"] > boundary
    assert [call[0] for call in native.calls].count("wait") == 1


def test_drawing_is_asked_for_before_the_pixels_are_frozen(owner):
    connection, native = owner
    saved = reference(connection)
    connection.capture(saved, cursor_capture=False)
    native.calls.clear()
    connection.capture(saved, cursor_capture=False)
    names = [call[0] for call in native.calls]
    assert names.index("rearm") < names.index("grab")


def test_window_destroyed_while_its_drawing_is_watched_is_an_unavailable_target(owner):
    connection, native = owner
    saved = reference(connection)
    connection.capture(saved, cursor_capture=False)

    def destroyed():
        native.events.append(module._NativeEvent("destroy", 1))
        raise module._NativeProtocolError(152, 7001)  # BadDamage, not BadWindow

    native.hooks["rearm"] = destroyed
    with pytest.raises(CaptureTargetUnavailableError, match="x11_reference_stale"):
        connection.capture(saved, cursor_capture=False)


def test_server_time_is_a_lower_bound_on_the_monotonic_clock_across_its_wrap(monkeypatch):
    now_ms = (5 << 32) + 10
    monkeypatch.setattr(module.time, "monotonic_ns", lambda: now_ms * 1_000_000 + 999_999)
    assert module.server_time_ns(4) == (now_ms - 6) * 1_000_000
    assert module.server_time_ns((1 << 32) - 5) == (now_ms - 15) * 1_000_000
    assert module.server_time_ns(11) == now_ms * 1_000_000  # a clock a millisecond ahead is not the future


def test_suspend_gives_back_what_capturing_acquired_and_next_frame_keeps_the_same_claim(owner):
    connection, native = owner
    saved = reference(connection)
    before, pixels = connection.capture(saved, cursor_capture=False)
    claims = dict(connection._claims)
    sequence = connection._sequence
    assert connection.suspend_capture() is None
    assert not native.watched
    calls = len(native.calls)
    assert connection.suspend_capture() is None
    assert len(native.calls) == calls and connection._claims == claims
    assert connection.authority == saved["authority"] and connection._sequence == sequence
    assert not native.pixmaps and not native.closed
    after, resumed_pixels = connection.capture(saved, cursor_capture=False)
    assert after["window"]["reference"] == saved and resumed_pixels == pixels
    assert after["window"]["geometry_revision"] == before["window"]["geometry_revision"]
    assert after["sequence"] == before["sequence"] + 1
    connection.close()
    calls = len(native.calls)
    with pytest.raises(CaptureTargetUnavailableError, match="x11_connection_closed"):
        connection.suspend_capture()
    assert len(native.calls) == calls


def test_window_without_its_own_surface_is_redirected_and_waits_for_the_next_drawing(owner):
    connection, native = owner
    saved = reference(connection)
    native.backings.clear()
    native.animated = False
    for _ in range(2):  # what other windows covered was not kept: an old drawing is not enough
        with pytest.raises(CaptureFramePendingError, match="x11_frame_pending"):
            connection.capture(saved, cursor_capture=False)
    assert not native.pixmaps and not native.grabbed
    assert [call for call in native.calls if call[0] == "redirect"] == [("redirect", 1)]
    assert not any(call[0] in ("copy", "image") for call in native.calls)
    native.draw()
    assert connection.capture(saved, cursor_capture=False)[0]["window"]["reference"] == saved
    connection.suspend_capture()
    assert ("unredirect", 1) in native.calls


def test_redirected_window_is_captured_within_one_waiting_request(owner):
    connection, native = owner
    saved = reference(connection)
    native.backings.clear()
    metadata, _ = connection.capture(saved, cursor_capture=False, wait_ms=1000)
    assert metadata["window"]["reference"] == saved


def test_server_written_pixels_are_returned_as_the_stores_token(owner):
    connection, native = owner
    saved = reference(connection)
    token = bytes([1, 2, 3, 255]) * 2
    connection._frame_store = object()
    native.shared_image = lambda _pixmap, _surface, frames: token if frames is connection._frame_store else None
    _, pixels = connection.capture(saved, cursor_capture=False)
    assert pixels is token and "image" not in [call[0] for call in native.calls]
    _, pixels = connection.capture(saved, cursor_capture=True)  # a blended cursor needs owned pixels
    assert isinstance(pixels, bytes) and pixels is not token


def test_resize_uses_fresh_pixmap_but_preserves_same_window_token(owner):
    connection, native = owner
    saved = reference(connection)
    before, _ = connection.capture(saved, cursor_capture=False)
    old_named = [call[1] for call in native.calls if call[0] == "copy"][-1]
    native.windows[1] = replace(native.windows[1], width=3)
    native.events.append(module._NativeEvent("configure", 1, True))
    after, pixels = connection.capture(saved, cursor_capture=False)
    assert after["window"]["reference"] == saved
    assert after["window"]["geometry_revision"] > before["window"]["geometry_revision"]
    assert after["width"] == 3 and len(pixels) == 12
    new_named = [call[1] for call in native.calls if call[0] == "copy"][-1]
    assert old_named != new_named
    assert not native.pixmaps


def test_resize_during_image_returns_pending_and_releases_temporary_snapshot(owner):
    connection, native = owner
    saved = reference(connection)

    def resize():
        native.windows[1] = replace(native.windows[1], width=3)
        native.events.append(module._NativeEvent("configure", 1, True))

    native.hooks["image"] = resize
    with pytest.raises(CaptureFramePendingError, match="x11_frame_generation_changed"):
        connection.capture(saved, cursor_capture=False)
    assert native.pixmaps == {}
    metadata, pixels = connection.capture(saved, cursor_capture=False)
    assert metadata["width"] == 3 and len(pixels) == 12
    assert metadata["window"]["reference"] == saved


def test_ancestor_move_without_client_event_updates_physical_origin(owner):
    connection, native = owner
    saved = reference(connection)
    before = connection.resolve(saved)
    native.windows[1] = replace(native.windows[1], left=50)
    after, _ = connection.capture(saved, cursor_capture=False)
    assert after["window"]["reference"] == saved
    assert after["window"]["rect"]["left"] == 50
    assert after["window"]["geometry_revision"] > before["geometry_revision"]


@pytest.mark.parametrize("changes,event", [({"mapped": False}, "unmap"), ({"minimized": True}, "property")])
def test_unmapped_or_minimized_never_returns_stale_pixels_and_remap_keeps_claim(owner, changes, event):
    connection, native = owner
    saved = reference(connection)
    connection.capture(saved, cursor_capture=False)
    native.windows[1] = replace(native.windows[1], **changes)
    native.events.append(module._NativeEvent(event, 1, True))
    with pytest.raises(CaptureFramePendingError, match="x11_frame_pending"):
        connection.capture(saved, cursor_capture=False)
    assert not native.pixmaps
    native.windows[1] = replace(native.windows[1], mapped=True, minimized=False)
    native.events.append(module._NativeEvent("map", 1, True))
    assert connection.capture(saved, cursor_capture=False)[0]["window"]["reference"] == saved


def test_requested_cursor_is_blended_and_cannot_silently_be_omitted(owner):
    connection, native = owner
    saved = reference(connection)
    _, pixels = connection.capture(saved, cursor_capture=True)
    assert pixels[:4] == b"\xff\xff\xff\xff"
    native.cursor = None
    with pytest.raises(CaptureBackendUnavailableError, match="x11_cursor_unavailable"):
        connection.capture(saved, cursor_capture=True)
    assert connection.capture(saved, cursor_capture=False)[0]["window"]["reference"] == saved


def test_acquisition_failure_ungrabs_and_sanitizes_error(owner):
    connection, native = owner
    saved = reference(connection)

    def fail():
        raise RuntimeError("private display or window text")

    native.hooks["copy"] = fail
    with pytest.raises(CaptureBackendError, match="^x11_native_failed$") as result:
        connection.capture(saved, cursor_capture=False)
    assert result.value.code == "x11_native_failed"
    assert not native.grabbed
    assert not any(call[0] == "image" for call in native.calls)


def test_async_copy_protocol_error_is_checked_after_ungrab_and_releases_snapshot(owner):
    connection, native = owner
    saved = reference(connection)
    native.hooks["sync"] = lambda: (_ for _ in ()).throw(module._NativeProtocolError(8, 1001))
    with pytest.raises(CaptureFramePendingError, match="x11_frame_generation_changed"):
        connection.capture(saved, cursor_capture=False)
    assert not native.grabbed and not native.pixmaps
    assert not any(call[0] == "image" for call in native.calls)


def test_claim_table_is_bounded_without_silent_eviction(owner, monkeypatch):
    connection, native = owner
    monkeypatch.setattr(module, "MAX_WINDOWS", 2)
    saved = reference(connection)
    native.windows[2] = replace(native.windows[1])
    native.windows[3] = replace(native.windows[1])
    native.listed = [2]
    connection.enumerate_windows()
    native.listed = [3]
    with pytest.raises(CaptureBackendError, match="x11_property_invalid"):
        connection.enumerate_windows()
    assert connection.resolve(saved)["reference"] == saved


def test_close_releases_display_and_rejects_old_claim(owner):
    connection, native = owner
    saved = reference(connection)
    connection.capture(saved, cursor_capture=False)
    connection.close()
    connection.close()
    assert native.closed and not native.pixmaps
    assert native.calls.count(("close",)) == 1
    with pytest.raises(CaptureTargetUnavailableError, match="x11_connection_closed"):
        connection.resolve(saved)


def test_destroyed_window_has_no_cached_backing_or_numeric_cleanup_after_xid_reuse(owner):
    connection, native = owner
    saved = reference(connection)
    connection.capture(saved, cursor_capture=False)
    native.events.append(module._NativeEvent("destroy", 1, True))
    connection.close()
    assert ("unredirect", 1) not in native.calls
    assert native.closed and not native.pixmaps


def test_cleanup_failure_is_bounded_and_close_is_not_retried(owner):
    connection, native = owner
    saved = reference(connection)
    connection.capture(saved, cursor_capture=False)
    native.hooks["close"] = lambda: (_ for _ in ()).throw(RuntimeError("private value"))
    with pytest.raises(CaptureBackendError, match="^x11_native_cleanup_failed$"):
        connection.close()
    connection.close()
    assert native.calls.count(("close",)) == 1


def frame_hierarchy(native):
    native.backings = {10}
    native.parents = {1: 10, 10: native._root}
    native.windows[10] = replace(native.windows[1], process_id=9999, left=-25, top=5,
                                width=20, height=20, border_width=2)


def test_reparented_client_uses_existing_frame_backing_and_exact_border_crop(owner):
    connection, native = owner
    frame_hierarchy(native)
    saved = reference(connection)
    metadata, pixels = connection.capture(saved, cursor_capture=False)
    assert metadata["window"]["reference"] == saved
    assert metadata["window"]["process_id"] == 100  # WM PID never substitutes for client PID.
    assert (metadata["width"], metadata["height"], len(pixels)) == (2, 1, 8)
    copy = [call for call in native.calls if call[0] == "copy"][-1]
    assert copy[2:] == (7, 7, 24)  # client->frame(5,5) + frame border(2,2).
    assert [call[1] for call in native.calls if call[0] == "name"] == [1, 10]
    assert not native.pixmaps


def test_actual_provider_visual_and_depth_decode_inherited_client_rectangle(owner):
    connection, native = owner
    frame_hierarchy(native)
    native.windows[10] = replace(native.windows[10], depth=32, visual=32)
    metadata, pixels = connection.capture(reference(connection), cursor_capture=False)
    assert pixels == bytes([32, 64, 128, 128]) * 2
    assert metadata["window"]["process_id"] == 100
    assert [call for call in native.calls if call[0] == "copy"][-1][-1] == 32


def test_ancestor_switch_without_client_origin_change_updates_frame_projection_revision(owner):
    connection, native = owner
    frame_hierarchy(native)
    saved = reference(connection)
    before, _ = connection.capture(saved, cursor_capture=False)
    native.windows[11] = replace(native.windows[10])
    native.parents[1] = 11
    native.parents[11] = native._root
    native.backings = {11}
    after, _ = connection.capture(saved, cursor_capture=False)
    assert after["window"]["reference"] == saved
    assert after["window"]["rect"] == before["window"]["rect"]
    assert after["window"]["geometry_revision"] > before["window"]["geometry_revision"]
    assert not native.pixmaps


def test_unredirected_ancestor_on_next_frame_never_returns_cached_pixels(owner):
    connection, native = owner
    frame_hierarchy(native)
    saved = reference(connection)
    connection.capture(saved, cursor_capture=False)
    native.backings.clear()
    images = [call[0] for call in native.calls].count("image")
    with pytest.raises(CaptureFramePendingError, match="x11_frame_pending"):
        connection.capture(saved, cursor_capture=False)
    assert [call[0] for call in native.calls].count("image") == images and ("redirect", 1) in native.calls
    assert not native.pixmaps
    assert connection.resolve(saved)["reference"] == saved


def test_provider_badwindow_does_not_retire_live_client_claim(owner):
    connection, native = owner
    frame_hierarchy(native)
    saved = reference(connection)
    native.hooks["name"] = lambda: (_ for _ in ()).throw(module._NativeProtocolError(3, 10))
    with pytest.raises(CaptureFramePendingError, match="x11_frame_generation_changed"):
        connection.capture(saved, cursor_capture=False)
    assert connection.resolve(saved)["reference"] == saved
    assert connection.capture(saved, cursor_capture=False)[0]["window"]["reference"] == saved


def test_free_snapshot_failure_still_attempts_named_pixmap_release(owner):
    connection, native = owner
    saved = reference(connection)
    native.hooks["free"] = lambda: (_ for _ in ()).throw(RuntimeError("private failure"))
    with pytest.raises(CaptureBackendError, match="x11_native_cleanup_failed"):
        connection.capture(saved, cursor_capture=False)
    frees = [call[1] for call in native.calls if call[0] == "free"]
    assert len(frees) == 2 and len(set(frees)) == 2
    named = [call[1] for call in native.calls if call[0] == "copy"][-1]
    assert named in frees and named not in native.pixmaps
    connection.close()
    assert native.closed and not native.pixmaps


def test_clipped_intermediate_ancestor_rejects_full_client_frame(owner):
    connection, native = owner
    frame_hierarchy(native)
    native.windows[10] = replace(native.windows[10], width=6)  # client projects x5+width2.
    saved = reference(connection)
    with pytest.raises(CaptureBackendUnavailableError, match="x11_window_hierarchy_unsupported"):
        connection.capture(saved, cursor_capture=False)
    assert not any(call[0] == "copy" for call in native.calls)
    assert not native.pixmaps and not native.grabbed


@pytest.mark.parametrize("parents", [{1: 2, 2: 1}, {1: 2, 2: 3, 3: 4}])
def test_hierarchy_loop_and_depth_limit_are_bounded(owner, monkeypatch, parents):
    connection, native = owner
    native.backings.clear()
    native.parents = parents
    for window in (2, 3, 4):
        native.windows[window] = replace(native.windows[1])
    monkeypatch.setattr(module, "MAX_WINDOW_ANCESTORS", 3)
    with pytest.raises(CaptureBackendUnavailableError, match="x11_window_hierarchy_unsupported"):
        connection.capture(reference(connection), cursor_capture=False)
    assert not native.pixmaps and not native.grabbed
    assert not any(call[0] == "name" and call[1] == native._root for call in native.calls)


@pytest.mark.parametrize("operation", ["enumerate_windows", "suspend_capture"])
def test_thread_affinity_prevents_concurrent_xlib_access(owner, operation):
    connection, native = owner
    errors = []

    def other_thread():
        try:
            getattr(connection, operation)()
        except Exception as error:
            errors.append(error)

    thread = threading.Thread(target=other_thread)
    thread.start()
    thread.join(timeout=2)
    assert len(errors) == 1
    assert errors[0].code == "x11_worker_thread_required"
    assert not native.calls


def test_xres_mask_abi_is_unsigned_int_not_native_unsigned_long():
    assert module._XResClientIdSpec._fields_ == [("client", C.c_ulong), ("mask", C.c_uint)]
    assert module._XResClientIdValue._fields_[1:] == [("length", C.c_long), ("value", C.c_void_p)]


@pytest.mark.parametrize("status,returned_pid,expected", [(0, 321, 321), (0, -1, 0), (1, 321, 0)])
def test_xres_success_zero_and_unknown_pid_never_fall_back_to_ewmh(status, returned_pid, expected):
    native = module._NativeX11.__new__(module._NativeX11)
    native._display = 1
    storage = (module._XResClientIdValue * 1)()
    storage[0].spec = module._XResClientIdSpec(123, 2)
    storage[0].length = 4

    def query(_display, count, specs, count_out, values_out):
        assert count == 1
        spec = C.cast(specs, C.POINTER(module._XResClientIdSpec)).contents
        assert spec.client == 123 and spec.mask == 2
        C.cast(count_out, C.POINTER(C.c_long))[0] = 1
        C.cast(values_out, C.POINTER(C.c_void_p))[0] = C.addressof(storage)
        return status

    native._xres = Mock(XResQueryClientIds=query)
    native._xres.XResGetClientPid.return_value = returned_pid
    native._request = lambda operation: operation()
    assert native._verified_pid(123) == expected
    native._xres.XResClientIdsDestroy.assert_called_once()


@pytest.mark.parametrize("bad_stride", [False, True])
def test_pixmap_ximage_zero_masks_use_captured_visual_and_image_memory_is_destroyed(bad_stride):
    native = module._NativeX11.__new__(module._NativeX11)
    native._display = 1
    data = C.create_string_buffer(bytes([1, 2, 3, 0]))
    image = module._XImage()
    image.width, image.height, image.format, image.depth = 1, 1, 2, 24
    image.data = C.addressof(data)
    image.bits_per_pixel = 32
    image.bytes_per_line = 3 if bad_stride else 4
    native._xlib = Mock()
    native._xlib.XGetImage.return_value = C.pointer(image)
    native._request = lambda operation: operation()
    window = module._NativeWindow(0, "", "", True, False, 0, 0, 1, 1)
    if bad_stride:
        with pytest.raises(module.X11PixelsError, match="x11_pixel_format_unsupported"):
            native.image(2, window)
    else:
        description, owned = native.image(2, window)
        assert (description.red_mask, description.green_mask, description.blue_mask) == (0xFF0000, 0xFF00, 0xFF)
        assert owned == bytes([1, 2, 3, 0])
    native._xlib.XDestroyImage.assert_called_once()


def property_native(*, data, format=8, remaining=0, actual_type=1):
    native = module._NativeX11.__new__(module._NativeX11)
    native._display = 1
    native._atoms = {"label": 1, "TYPE": 1}
    storage = C.create_string_buffer(data)
    native._storage = storage

    def get(_display, _window, _property, _offset, length, _delete, _type,
            type_out, format_out, count_out, remaining_out, pointer_out):
        assert length <= (module.MAX_PROPERTY_BYTES + 3) // 4
        C.cast(type_out, C.POINTER(C.c_ulong))[0] = actual_type
        C.cast(format_out, C.POINTER(C.c_int))[0] = format
        C.cast(count_out, C.POINTER(C.c_ulong))[0] = len(data) // (format // 8)
        C.cast(remaining_out, C.POINTER(C.c_ulong))[0] = remaining
        C.cast(pointer_out, C.POINTER(C.c_void_p))[0] = C.addressof(storage)
        return 0

    native._xlib = Mock(XGetWindowProperty=get)
    native._request = lambda operation: operation()
    return native


def test_label_prefix_is_bounded_but_root_state_cannot_accept_truncation():
    native = property_native(data=b"long title", remaining=100000)
    assert native._property(1, "label", format=8, type_name="TYPE", label_prefix=True) == b"long title"
    with pytest.raises(CaptureBackendError, match="x11_property_invalid"):
        native._property(1, "label", format=8, type_name="TYPE")
    assert native._xlib.XFree.call_count == 2


def test_wrong_native_property_type_still_releases_c_memory():
    native = property_native(data=b"private", actual_type=2)
    with pytest.raises(CaptureBackendError, match="^x11_property_invalid$"):
        native._property(1, "label", format=8, type_name="TYPE", label_prefix=True)
    native._xlib.XFree.assert_called_once()


def test_native_grab_confirmation_failure_releases_server_before_raising():
    native = module._NativeX11.__new__(module._NativeX11)
    native._display = 1
    native._grabbed = False
    native._xlib = Mock()
    native._errors = []

    def sync(_display, _discard):
        if native._grabbed:
            native._errors.append((8, 1))

    native._xlib.XSync.side_effect = sync
    with pytest.raises(module._NativeProtocolError):
        native.grab()
    assert not native._grabbed
    native._xlib.XUngrabServer.assert_called_once_with(1)
    native._xlib.XFlush.assert_called_once_with(1)


@pytest.fixture
def native_xvfb():
    if sys.platform != "linux" or os.environ.get("SCREPH_TEST_X11") != "1":
        pytest.skip("Explicit Linux X11 qualification requires SCREPH_TEST_X11=1")
    binary = shutil.which("Xvfb")
    if binary is None:
        pytest.fail("Opt-in X11 qualification requires an existing Xvfb executable")
    read_fd, write_fd = os.pipe()
    server = None
    try:
        server = subprocess.Popen(
            [binary, "-displayfd", str(write_fd), "-screen", "0", "800x600x24", "-nolisten", "tcp",
             "+extension", "COMPOSITE", "+extension", "XFIXES", "+extension", "RENDER"],
            pass_fds=(write_fd,), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        os.close(write_fd)
        write_fd = -1
        ready, _, _ = select.select([read_fd], [], [], 5)
        if not ready:
            pytest.fail("Xvfb did not publish a display within the native startup deadline")
        number = os.read(read_fd, 32).decode("ascii").strip()
        if not number.isdigit() or server.poll() is not None:
            pytest.fail("Xvfb did not start a qualified test display")
        yield ":" + number
    finally:
        os.close(read_fd)
        if write_fd >= 0:
            os.close(write_fd)
        if server is not None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)


_NATIVE_CLIENT = r'''
import ctypes as C
import json
import os
from screen_selector.capture.backends import x11_connection as module
from screph_capture.contracts import CaptureFramePendingError, CaptureTargetUnavailableError
from screph_capture.window_contracts import WindowFrame

depth = int(os.environ["SCREPH_TEST_X11_DEPTH"])
connection = module.X11WindowConnection(worker_process=True)
native = connection._native
x, d, root = native._xlib, native._display, native._root
bind = module._bind
u, i, p = C.c_ulong, C.c_int, C.POINTER
bind(x, "XCreateSimpleWindow", [C.c_void_p,u,i,i,C.c_uint,C.c_uint,C.c_uint,u,u], u)
bind(x, "XMapWindow", [C.c_void_p,u], i)
bind(x, "XRaiseWindow", [C.c_void_p,u], i)
bind(x, "XSetForeground", [C.c_void_p,C.c_void_p,u], i)
bind(x, "XFillRectangle", [C.c_void_p,u,C.c_void_p,i,i,C.c_uint,C.c_uint], i)
bind(x, "XChangeProperty", [C.c_void_p,u,u,u,i,i,p(C.c_ubyte),i], i)
bind(x, "XResizeWindow", [C.c_void_p,u,C.c_uint,C.c_uint], i)
bind(x, "XDestroyWindow", [C.c_void_p,u], i)

class VisualInfo(C.Structure):
    _fields_ = [("visual",C.c_void_p),("visualid",u),("screen",i),("depth",i),("visual_class",i),
                ("red_mask",u),("green_mask",u),("blue_mask",u),("colormap_size",i),("bits_per_rgb",i)]
class WindowAttributes(C.Structure):
    _fields_ = [("background_pixmap",u),("background_pixel",u),("border_pixmap",u),("border_pixel",u),
                ("bit_gravity",i),("win_gravity",i),("backing_store",i),("backing_planes",u),
                ("backing_pixel",u),("save_under",i),("event_mask",C.c_long),
                ("do_not_propagate_mask",C.c_long),("override_redirect",i),("colormap",u),("cursor",u)]

if depth == 24:
    frame = x.XCreateSimpleWindow(d,root,20,30,20,20,2,0,0)
    window = x.XCreateSimpleWindow(d,frame,2,3,10,6,1,0,0)
else:
    bind(x, "XDefaultScreen", [C.c_void_p], i)
    bind(x, "XMatchVisualInfo", [C.c_void_p,i,i,i,p(VisualInfo)], i)
    bind(x, "XCreateColormap", [C.c_void_p,u,C.c_void_p,i], u)
    bind(x, "XCreateWindow", [C.c_void_p,u,i,i,C.c_uint,C.c_uint,C.c_uint,i,C.c_uint,
                             C.c_void_p,u,p(WindowAttributes)], u)
    visual = VisualInfo()
    assert x.XMatchVisualInfo(d,x.XDefaultScreen(d),32,4,C.byref(visual)), "32-bit TrueColor visual unavailable"
    attributes = WindowAttributes()
    attributes.colormap = x.XCreateColormap(d,root,visual.visual,0)
    frame = x.XCreateWindow(d,root,20,30,20,20,2,32,1,visual.visual,(1<<1)|(1<<3)|(1<<13),C.byref(attributes))
    window = x.XCreateWindow(d,frame,2,3,10,6,1,32,1,visual.visual,(1<<1)|(1<<3)|(1<<13),C.byref(attributes))
assert window
x.XMapWindow(d,frame)
x.XMapWindow(d,window)
native.sync()
# A separate connection is the fixture compositor.  The provider must never
# invent an initialized backing for an existing unredirected/occluded client.
compositor = x.XOpenDisplay(None)
assert compositor
event,error,major,minor = i(),i(),i(),i()
assert native._composite.XCompositeQueryExtension(compositor,C.byref(event),C.byref(error))
assert native._composite.XCompositeQueryVersion(compositor,C.byref(major),C.byref(minor))
bind(native._composite,"XCompositeRedirectWindow",[C.c_void_p,u,i],None)
native._composite.XCompositeRedirectWindow(compositor,frame,0)
x.XSync(compositor,0)
native._check_errors()

def property32(name, values):
    data = (u * len(values))(*values)
    x.XChangeProperty(d,root,native._atoms[name],native._atoms["WINDOW"],32,0,C.cast(data,p(C.c_ubyte)),len(values))
property32("_NET_CLIENT_LIST",[window])
property32("_NET_ACTIVE_WINDOW",[window])
native.sync()
info = connection.enumerate_windows()[0]
reference = info["reference"]
assert connection.foreground_window()["reference"] == reference

def capture_ready():
    for _ in range(4):
        try:
            return connection.capture(reference,cursor_capture=False)
        except CaptureFramePendingError:
            continue
    raise AssertionError("Native surface did not settle")

# Render the entire pre-existing fixture compositor backing before acquisition.
# No browser/desktop/private application pixels are involved in qualification.
gc = x.XCreateGC(d,window,0,None)
color = 0x00ff0000 if depth == 24 else 0x80800000
x.XSetForeground(d,gc,color)
x.XFillRectangle(d,window,gc,0,0,10,6)
native.sync()
occluder = x.XCreateSimpleWindow(d,root,20,30,20,20,0,0,0x000000ff)
x.XMapWindow(d,occluder)
x.XRaiseWindow(d,occluder)
native.sync()
metadata,pixels = capture_ready()
WindowFrame.from_payload(metadata,pixels)
expected = bytes([0,0,255,255]) if depth == 24 else bytes([0,0,255,128])
assert pixels[:4] == pixels[-4:] == expected, (depth,pixels[:4])
assert metadata["window"]["rect"]["left"] == 25
assert metadata["window"]["rect"]["top"] == 36

x.XResizeWindow(d,window,12,8)
native.sync()
capture_ready()
x.XFillRectangle(d,window,gc,0,0,12,8)
native.sync()
after,pixels = capture_ready()
assert after["window"]["reference"] == reference
assert after["window"]["geometry_revision"] > metadata["window"]["geometry_revision"]
assert (after["width"],after["height"]) == (12,8)
assert pixels[:4] == pixels[-4:] == expected
# Requested cursor must really be available.  Missing XFixes is a failure after opt-in.
cursor_metadata,cursor_pixels = connection.capture(reference,cursor_capture=True)
WindowFrame.from_payload(cursor_metadata,cursor_pixels)
x.XFreeGC(d,gc)
x.XDestroyWindow(d,window)
native.sync()
try:
    connection.resolve(reference)
except CaptureTargetUnavailableError:
    pass
else:
    raise AssertionError("Destroyed native claim remained valid")
connection.close()
x.XCloseDisplay(compositor)
print(json.dumps({"depth":depth,"qualified":True}))
'''


@pytest.mark.parametrize("depth", [24, 32])
def test_opt_in_xvfb_own_client_surface_occlusion_resize_alpha_and_destroy(native_xvfb, depth):
    environment = {**os.environ, "DISPLAY": native_xvfb, "SCREPH_TEST_X11_DEPTH": str(depth)}
    result = subprocess.run([sys.executable, "-c", _NATIVE_CLIENT], env=environment,
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"depth": depth, "qualified": True}
