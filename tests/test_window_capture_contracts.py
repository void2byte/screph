"""The window capture boundary never separates frame identity from geometry."""
from dataclasses import replace
import json
from pathlib import Path
import struct
import subprocess
import sys
import textwrap

import pytest

from screph_capture.live_protocol import decode_message, encode_message
from screph_process.pipe_transport import BoundedProcessTransport
from screph_capture.contracts import FramePacket, PhysicalRect
from screph_capture.window_contracts import WindowFrame, WindowInfo
from screph_capture.window_target import WindowHint, WindowReference


def test_saved_window_hint_has_no_live_identity_or_implicit_coercion():
    hint = window().hint
    assert WindowHint.from_dict(hint.to_dict()) == hint
    assert set(hint.to_dict()) == {"provider", "title", "class_name"}
    for change in ({"native_id": 42}, {"authority": "a" * 32}, {"provider": "wayland"},
                   {"title": "я" * 257}, {"class_name": "x\0y"}):
        with pytest.raises(ValueError):
            WindowHint.from_dict({**hint.to_dict(), **change})


def test_canonical_window_provenance_requires_frame_and_hint_without_rebind_authority():
    from schemas.project_validation import CANONICAL_PROJECT_SCHEMA_URI, canonical_project_schema_validator

    validator = canonical_project_schema_validator().evolve(schema={
        "$ref": CANONICAL_PROJECT_SCHEMA_URI + "#/$defs/window_capture_target",
    })
    value = frame()
    target = {
        "kind": "window", "coordinate_space": "screen_physical_px",
        "window_hint": value.window.hint.to_dict(), "provider": "x11",
        "source_id": value.packet.source_id, "geometry_revision": value.window.geometry_revision,
        "sequence": value.packet.sequence, "captured_at_ns": value.packet.captured_at_ns,
        "rect": {"x": -1280, "y": 20, "w": 2, "h": 1},
    }
    assert list(validator.iter_errors(target)) == []
    for key in ("window_hint", "source_id", "geometry_revision", "sequence", "captured_at_ns"):
        assert list(validator.iter_errors({k: v for k, v in target.items() if k != key}))
    for change in ({"window_hwnd": 42}, {"reference": value.window.reference.to_dict()},
                   {"window_hint": {**target["window_hint"], "native_id": 42}}):
        assert list(validator.iter_errors({**target, **change}))


def reference():
    return WindowReference("x11", "a" * 32, "b" * 32, 42)


def window():
    return WindowInfo(reference(), 123, "Selected window", "TestApp", True, False,
                      PhysicalRect(-1280, 20, 2, 1), 1)


def frame():
    target = window()
    packet = FramePacket(1, 100, 2, 1, 8, b"\x00\x11\x22\xff" * 2,
                         "window", target.reference.source_id)
    return WindowFrame(target, packet)


def metadata(value):
    return {"window": value.window.to_dict(), **{
        name: getattr(value.packet, name) for name in (
            "sequence", "captured_at_ns", "width", "height", "stride", "pixel_format")}}


def test_same_native_id_in_another_provider_epoch_is_a_different_source():
    original = frame()
    replacement = replace(original.window.reference, authority="c" * 32)
    assert replacement.source_id != original.packet.source_id
    assert WindowReference.from_dict(replacement.to_dict()) == replacement
    with pytest.raises(ValueError, match="different claim"):
        WindowFrame(replace(original.window, reference=replacement), original.packet)


def test_bgr_projection_is_dense_and_cannot_change_the_native_wire_format():
    original = frame()
    packet = replace(original.packet, pixel_format="bgr8", stride=6, pixels=bytes(6))
    bgr = WindowFrame(original.window, packet)
    assert bgr.packet.pixels is packet.pixels
    with pytest.raises(ValueError):
        WindowFrame.from_payload(metadata(bgr), packet.pixels)
    with pytest.raises(ValueError):
        replace(packet, stride=8, pixels=bytes(8))
    with pytest.raises(ValueError):
        replace(packet, source_kind="desktop")


def test_frame_roundtrip_preserves_negative_origin_and_geometry_revision():
    original = frame()
    restored = WindowFrame.from_payload(metadata(original), original.packet.pixels)
    assert restored == original
    assert restored.window.rect.left == -1280
    assert WindowInfo.from_dict(original.window.to_dict()) == original.window


@pytest.mark.parametrize("change", [
    {"width": 1}, {"width": True}, {"height": 2}, {"stride": 4},
    {"sequence": True}, {"sequence": 0}, {"captured_at_ns": -1},
    {"pixel_format": "rgba8"}, {"pixel_format": "bgr8"}, {"unexpected": 0},
])
def test_frame_boundary_rejects_mismatched_or_ambiguous_payload(change):
    original = frame()
    with pytest.raises(ValueError):
        WindowFrame.from_payload({**metadata(original), **change}, original.packet.pixels)


@pytest.mark.parametrize("pixels", [b"short", b"\0" * 9, bytearray(8)])
def test_window_frame_requires_an_exact_owned_byte_payload(pixels):
    with pytest.raises(ValueError):
        WindowFrame.from_payload(metadata(frame()), pixels)


@pytest.mark.parametrize("change", [{"mapped": False}, {"minimized": True}])
def test_unmapped_window_cannot_publish_old_pixmap_as_current_frame(change):
    original = frame()
    with pytest.raises(ValueError, match="unmapped window"):
        WindowFrame(replace(original.window, **change), original.packet)


@pytest.mark.parametrize("change", [
    {"provider": []}, {"provider": "wayland"}, {"authority": "a" * 31},
    {"token": "B" * 32}, {"native_id": True}, {"native_id": 0},
    {"native_id": 2**32}, {"hwnd": 42},
])
def test_reference_description_has_no_implicit_native_id_or_provider_coercion(change):
    with pytest.raises(ValueError):
        WindowReference.from_dict({**reference().to_dict(), **change})


def test_metadata_enforces_wire_byte_bounds_and_physical_integer_pixels():
    for change in ({"title": "я" * 257}, {"class_name": "x\0y"},
                   {"geometry_revision": True}, {"process_id": -1},
                   {"rect": PhysicalRect(0.5, 0, 2, 1)},
                   {"rect": PhysicalRect(0, 0, 32768, 32768)}):
        with pytest.raises(ValueError):
            replace(window(), **change)


def test_framing_uses_per_consumer_budget_without_changing_default_lane():
    message = encode_message({"kind": "frame"}, b"x" * 24, max_frame_bytes=24)
    with pytest.raises(ValueError, match="payload size"):
        decode_message(bytearray(message), max_frame_bytes=16)
    pending = bytearray(message[:-1])
    assert decode_message(pending, max_frame_bytes=24) is None
    pending.extend(message[-1:])
    assert decode_message(pending, max_frame_bytes=24)[1] == b"x" * 24
    assert pending == b""
    with pytest.raises(ValueError, match="byte limit"):
        encode_message({}, b"x" * 25, max_frame_bytes=24)


def test_framing_rejects_non_object_header_before_payload_read():
    header = json.dumps([{"pixel_bytes": 0}]).encode()
    with pytest.raises(ValueError, match="header object"):
        decode_message(bytearray(struct.pack("!I", len(header)) + header))


@pytest.mark.parametrize("budget", [None, True, -1, 0, 1.5, float("inf"), 256 * 1024 * 1024])
def test_transport_refuses_unbounded_output_before_creating_a_worker(budget):
    with pytest.raises(ValueError, match="budget"):
        BoundedProcessTransport(("unused",), max_command_bytes=8192, max_stdout_bytes=budget)


@pytest.mark.parametrize("budget", [None, True, -1, 0, 1.5, float("inf"),64*1024*1024+1])
def test_transport_refuses_invalid_command_budget_before_creating_a_worker(budget):
    with pytest.raises(ValueError, match="budget"):
        BoundedProcessTransport(("unused",), max_command_bytes=budget, max_stdout_bytes=32)


def test_process_transport_checks_byte_budget_before_conversion():
    class ConvertOnDemand:
        def __bytes__(self):
            pytest.fail("Unvalidated command conversion must not run")

    transport = BoundedProcessTransport(("unused",), max_command_bytes=8, max_stdout_bytes=32)
    for value in (10**9, ConvertOnDemand()):
        with pytest.raises(ValueError, match="contain bytes"):
            transport.send(value)
    oversized = memoryview(bytearray(16)).cast("I")
    assert len(oversized) == 4 and oversized.nbytes == 16
    with pytest.raises(ValueError, match="byte bound"):
        transport.send(oversized)
    transport.send(memoryview(b"command"))
    assert tuple(transport._commands) == (b"command",)


@pytest.mark.parametrize("entry", ["main.py", "pro_agent_main.py"])
@pytest.mark.parametrize("module,platform,flag,function", [
    ("screph_capture.x11_window_worker", "linux", "--internal-x11-window-worker", "main"),
    ("screph_capture.win32_window_worker", "win32", "--internal-win32-window-worker", "main"),
    ("screen_selector.tray.x11_hotkey_worker", "linux", "--screph-x11-hotkeys-worker", "worker_main"),
])
def test_native_worker_entry_precedes_gui_and_runtime_bootstrap(entry, module, platform, flag, function):
    root = Path(__file__).resolve().parents[1]
    code = textwrap.dedent('''
        import importlib.abc
        import runpy
        import sys
        import types

        entry, module, platform, flag, function = sys.argv[1:]
        class NoBootstrap(importlib.abc.MetaPathFinder):
            def find_spec(self, fullname, path=None, target=None):
                if fullname.split('.')[0] in {'PySide6', 'gui', 'auth', 'auth_core', 'llm'}:
                    raise AssertionError('Native worker entered application bootstrap: ' + fullname)
        sys.meta_path.insert(0, NoBootstrap())
        helper = types.ModuleType(module)
        setattr(helper, function, lambda: 23)
        sys.modules[helper.__name__] = helper
        sys.platform = platform
        sys.argv = [entry, flag]
        runpy.run_path(entry, run_name='__main__')
    ''')
    result = subprocess.run([sys.executable, "-c", code, str(root / entry), module, platform, flag, function], cwd=root,
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 23, result.stdout + result.stderr


def test_transport_admits_explicit_large_ram_image_budget_without_starting():
    transport=BoundedProcessTransport(("unused",),max_command_bytes=64_032_772,max_stdout_bytes=16_000_004)
    assert transport._max_command_bytes==64_032_772
    assert transport.snapshot()['pid']==0


def test_partial_pipe_writes_retain_one_backing_buffer():
    import io
    import time
    from types import SimpleNamespace

    sent = bytearray()
    buffers = []

    class Owner:
        kind = "linux_owned_session"
        cleanup_status = "session_empty"
        released = contained = True

        def __init__(self, _cleanup_error):
            self.process = SimpleNamespace(pid=1, stdin=io.BytesIO(), stdout=io.BytesIO(), stderr=io.BytesIO())

        def start(self, *args, **kwargs): pass
        def has_exited(self): return len(sent) == 10
        def read_available(self, stream, budget): return b""

        def write_available(self, data):
            assert isinstance(data, memoryview)
            buffers.append(data.obj)
            count = min(3, len(data))
            sent.extend(data[:count])
            return count

        def wait_for_io(self, *args): pass
        def signal_stop(self): pass
        def finish_process(self, **kwargs): return True, 0
        def close_containment(self): pass

    transport = BoundedProcessTransport(("fixture",), max_command_bytes=10, max_stdout_bytes=32,
                                        process_owner_factory=Owner)
    transport.send(b"0123456789")
    transport.start()
    deadline = time.monotonic() + 2
    while transport.snapshot()["thread_alive"]:
        assert time.monotonic() < deadline
        time.sleep(.005)
    assert sent == b"0123456789" and len(buffers) == 4
    assert all(item is buffers[0] for item in buffers)
    assert transport.snapshot()["cleanup"]["complete"] is True
