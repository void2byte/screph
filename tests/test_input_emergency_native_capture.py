"""Opt-in neutral Windows qualification; finite small fixtures and ZERO input."""
from concurrent.futures import ThreadPoolExecutor
import ctypes
from ctypes import wintypes
from functools import partial
import json
import os
import sys
import time
from uuid import uuid4
import numpy as np
import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32" or os.getenv("SCREPH_TEST_NATIVE_INPUT_INDICATOR") != "1" or not os.getenv("SCREPH_TEST_INPUT_MONITOR_DEVICE"),
    reason="Explicit neutral native UI/capture qualification only; never sends input")


def test_native_indicator_is_visible_passthrough_noactivate_and_absent_from_capture(tmp_path):
    import win32api as a
    import win32con as c
    import win32gui as g
    from PIL import Image
    from screph_input.input_devices.emergency import InputSafetyCoordinator, InputEmergencyStopped
    from screph_input.safety_ui import WindowsInputSafetyHost, warning_monitor_info
    from screph_input.input_devices.windows_coordinates import physical_coordinates
    from screph_capture.contracts import CaptureTarget, PhysicalRect, CaptureFramePendingError
    from screph_capture.mss_backend import MssRegionCaptureBackend
    from screph_capture.wgc_desktop_backend import WgcDesktopCaptureBackend
    from screph_capture.wgc_backend import WgcCaptureSession
    from screph_capture.window_process_provider import WindowProcessProvider
    from screph_capture.window_worker_protocol import WIN32_PROTOCOL
    user, dwm = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("dwmapi")
    # MSS initializes process DPI awareness. Do that public-provider preflight
    # before saving the fixture thread's inherited context; otherwise restoring
    # that token correctly inherits a different process default after capture.
    mss = MssRegionCaptureBackend()
    mss.prepare_rect(PhysicalRect(0, 0, 1, 1))
    dpi_scope = physical_coordinates()
    dpi_receipt = dpi_scope.__enter__()
    user.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowDisplayAffinity.restype = wintypes.BOOL
    foreground = g.GetForegroundWindow()
    monitor_device = os.environ["SCREPH_TEST_INPUT_MONITOR_DEVICE"]
    monitor = warning_monitor_info(monitor_device)
    left, top, right, bottom = monitor["Monitor"]
    work_left, work_top, work_right, work_bottom = monitor["Work"]
    center_x, center_y = (left + right) // 2, (top + bottom) // 2
    # No opaque fullscreen fixture: five small, neutral, owned windows only.
    regions = {"pill": PhysicalRect(center_x - 150, top + 4, 300, 56),
        "corner": PhysicalRect(left, top, 64, 64),
        "side": PhysicalRect(left, center_y - 32, 64, 64),
        "center": PhysicalRect(center_x - 32, center_y - 32, 64, 64),
        "dialog": PhysicalRect(work_right - 500, work_top + 62, 480, 170)}
    class_name = "ScrephSafetyV2Neutral-" + uuid4().hex
    instance, brush = a.GetModuleHandle(None), g.CreateSolidBrush(0x707070)
    cls = g.WNDCLASS()
    cls.hInstance, cls.lpszClassName, cls.lpfnWndProc, cls.hbrBackground = instance, class_name, g.DefWindowProc, brush
    g.RegisterClass(cls)
    fixtures = {}
    for name, rect in regions.items():
        # Windows 10 WGC rejects tool windows. The neutral app windows can be
        # captured individually while SW_SHOWNOACTIVATE preserves foreground.
        hwnd = g.CreateWindowEx(c.WS_EX_TOPMOST | c.WS_EX_APPWINDOW,
            class_name, name, c.WS_POPUP, rect.left - 5, rect.top - 5, rect.width + 10, rect.height + 10, 0, 0, instance, None)
        fixtures[name] = hwnd
        g.ShowWindow(hwnd, c.SW_SHOWNOACTIVATE)
        g.UpdateWindow(hwnd)
    # Cursor capture is an explicit provider option, not an image mask.
    wgc = WgcDesktopCaptureBackend(session_factory=partial(WgcCaptureSession, cursor_capture=False))
    windows = WindowProcessProvider(WIN32_PROTOCOL)
    safety = InputSafetyCoordinator(platform_factory=lambda owner: WindowsInputSafetyHost(owner, monitor_device=monitor_device))
    evidence = {"version": 2, "outgoing_input_events": 0, "arduino_io": 0,
        "fullscreen_opaque_fixture": False, "monitor": list(monitor["Monitor"]),
        "regions": {name: [r.left, r.top, r.width, r.height] for name, r in regions.items()},
        "monitor_device": monitor_device, "fixture_dpi": dpi_receipt,
        "providers": {}, "errors": []}
    references = {}
    baseline = {}
    host_closed = False
    capture_requests = ThreadPoolExecutor(max_workers=1)

    def while_pumping_fixtures(request, *args, **kwargs):
        # WGC can synchronously message the captured HWND during setup.
        future = capture_requests.submit(request, *args, **kwargs)
        while not future.done():
            g.PumpWaitingMessages()
            time.sleep(.01)
        return future.result()

    def settle():
        assert dwm.DwmFlush() == 0
        time.sleep(.10)
    def pixels(packet):
        return np.frombuffer(packet.pixels, np.uint8).reshape(packet.height, packet.stride)[:, :packet.width * 4].reshape(packet.height, packet.width, 4)[:, :, :3].copy()
    def window_pixels(name):
        deadline = time.monotonic() + 8
        while True:
            try:
                frame = while_pumping_fixtures(windows.capture, references[name], timeout=5, frame_wait=.25)
                result = pixels(frame.packet)
                rect = regions[name]
                return result[5:5 + rect.height, 5:5 + rect.width].copy()
            except CaptureFramePendingError:
                assert time.monotonic() < deadline
                g.PumpWaitingMessages()
                g.InvalidateRect(fixtures[name], None, True)
                g.UpdateWindow(fixtures[name])
                time.sleep(.025)
    def sample(provider, name):
        rect = regions[name]
        if provider == "mss":
            return pixels(mss.capture(CaptureTarget("region", rect=rect)))
        if provider == "wgc_desktop":
            wgc.close()  # Fresh native frame for each requested phase/ROI.
            wgc.prepare_rect(rect)
            return pixels(wgc.latest_frame())
        while_pumping_fixtures(windows.suspend_capture, timeout=5)
        return window_pixels(name)
    def record(provider, name, phase, actual):
        Image.fromarray(actual[:, :, ::-1]).save(tmp_path / (provider + "-" + name + "-" + phase + ".png"))
        original = baseline[(provider, name)]
        assert actual.shape == original.shape
        delta = actual.astype(np.int16) - original
        changed = np.any(delta != 0, axis=2)
        ys, xs = np.nonzero(changed)
        evidence["providers"].setdefault(provider, {}).setdefault(name, {})[phase] = {
            "equal": bool(np.array_equal(actual, original)), "changed_pixels": int(changed.sum()),
            "diff_bbox": None if not xs.size else [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1],
            "delta_min": delta.min(axis=(0, 1)).tolist(), "delta_max": delta.max(axis=(0, 1)).tolist()}

    def settle_desktop():
        # WGC can draw a system highlight around the captured display or
        # window. Close both sessions before looking for Screph pixels in MSS.
        wgc.close()
        while_pumping_fixtures(windows.suspend_capture, timeout=5)
        settle()

    def capture_round(phase):
        settle_desktop()
        for provider in ("mss", "wgc_desktop", "wgc_window"):
            for name in regions:
                try:
                    record(provider, name, phase, sample(provider, name))
                except Exception as exc:
                    evidence["errors"].append(provider + "/" + name + "/" + phase + ": " + repr(exc))
    try:
        windows.open(timeout=8)
        rows = windows.enumerate_windows(timeout=8)
        available = {row.reference.native_id: row.reference for row in rows}
        missing = [name for name, hwnd in fixtures.items() if hwnd not in available]
        assert not missing, f"Native window provider did not enumerate fixtures: {missing}"
        references = {name: available[hwnd] for name, hwnd in fixtures.items()}
        # Establish all capture-side effects before independent baseline reads.
        for name in regions:
            baseline[("wgc_window", name)] = sample("wgc_window", name)
        settle_desktop()
        for provider in ("mss", "wgc_desktop"):
            for name in regions:
                baseline[(provider, name)] = sample(provider, name)
        for (provider, name), actual in list(baseline.items()):
            record(provider, name, "baseline", actual)
        foreground = g.GetForegroundWindow()
        evidence["foreground_before_show"] = foreground
        from screph_input import InputWarning
        ticket = safety.reserve_ticket(warning=InputWarning(True, 4000))
        safety.ensure_ready()
        host = safety._platform
        hwnd = host.indicator_hwnd
        assert g.IsWindowVisible(hwnd) and safety.status().phase == "warning"
        styles = g.GetWindowLong(hwnd, c.GWL_EXSTYLE)
        assert styles & c.WS_EX_LAYERED and styles & c.WS_EX_TRANSPARENT and styles & c.WS_EX_NOACTIVATE
        for handle in (hwnd, host.dialog_hwnd):
            affinity = wintypes.DWORD()
            assert user.GetWindowDisplayAffinity(handle, ctypes.byref(affinity)) and affinity.value == 0x11
        assert tuple(host.monitor_rect) == tuple(monitor["Monitor"])
        assert host.dpi_receipt["active_awareness"] == 2
        evidence["host_dpi"] = host.dpi_receipt
        dialog_rect = g.GetWindowRect(host.dialog_hwnd)
        assert dialog_rect == (work_right - 500, work_top + 62, work_right - 20, work_top + 232)
        evidence["dialog_rect"] = list(dialog_rect)
        point = (center_x, top + 24)
        assert g.SendMessage(hwnd, c.WM_NCHITTEST, 0, (point[1] << 16) | (point[0] & 0xFFFF)) == c.HTTRANSPARENT
        assert g.GetForegroundWindow() == foreground
        with pytest.raises(InputEmergencyStopped, match="visibility"):
            safety.check_dispatch(ticket)
        shown_at = safety._warning_shown_at
        safety.wait_until_armed(ticket)
        admitted_at = time.monotonic()
        assert admitted_at - shown_at >= 4.0 and safety.status().armed
        safety.check_dispatch(ticket)  # Fence only; no transport/device exists.
        evidence["admission"] = {"shown_at": shown_at, "admitted_at": admitted_at,
            "visible_seconds_before_admission": admitted_at - shown_at, "armed": True}
        evidence["indicator"] = {"visible": True, "per_pixel_alpha": sys.getwindowsversion().build >= 22000,
            "affinity": 0x11, "styles": styles, "hit_test": "HTTRANSPARENT", "foreground_unchanged": True}
        capture_round("active")
        safety.latch("neutral qualification; no device participants")
        with pytest.raises(InputEmergencyStopped):
            safety.check_dispatch(ticket)
        deadline = time.monotonic() + 2
        while not g.IsWindowVisible(host.dialog_hwnd):
            assert time.monotonic() < deadline
            time.sleep(.02)
        assert g.GetForegroundWindow() == foreground
        evidence["dialog_visible"] = True
        settle()
        capture_round("stopped_dialog")
        host.close()
        host_closed = True
        assert not g.IsWindow(hwnd) and not g.IsWindow(host.dialog_hwnd)
        settle()
        capture_round("hidden_again")
        assert not evidence["errors"], evidence["errors"]
        assert all(result["equal"] for subjects in evidence["providers"].values() for phases in subjects.values() for result in phases.values()), evidence
    finally:
        failure_in_progress = sys.exc_info()[0] is not None
        if failure_in_progress:
            evidence["primary_failure"] = repr(sys.exc_info()[1])
        cleanups = [("host", lambda: None if host_closed or safety._platform is None else safety._platform.close()),
            ("wgc_desktop", wgc.close), ("mss", mss.close),
            ("window_worker", lambda: while_pumping_fixtures(windows.close, timeout=5)),
            ("capture_requests", capture_requests.shutdown)]
        cleanups += [("fixture:" + name, lambda h=hwnd: g.DestroyWindow(h) if g.IsWindow(h) else None) for name, hwnd in fixtures.items()]
        cleanups.append(("class", lambda: g.UnregisterClass(class_name, instance)))
        for label, cleanup in cleanups:
            try:
                result = cleanup()
                if label == "window_worker":
                    assert result
            except Exception as exc:
                evidence["errors"].append("cleanup " + label + ": " + repr(exc))
        try:
            dpi_scope.__exit__(None, None, None)
        except Exception as exc:
            evidence["errors"].append("cleanup fixture DPI: " + repr(exc))
        evidence["cleanup_confirmed"] = not any(error.startswith("cleanup ") for error in evidence["errors"])
        (tmp_path / "native-input-indicator-v2-evidence.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        if evidence["errors"] and not failure_in_progress:
            pytest.fail(str(evidence["errors"]))
