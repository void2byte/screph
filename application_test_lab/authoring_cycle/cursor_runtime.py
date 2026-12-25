"""Narrow live-fixture APIs for generated test programs; no recognition logic."""
from __future__ import annotations

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import json
import math
from pathlib import Path
import time


@contextmanager
def physical_desktop():
    api = ctypes.WinDLL("user32", use_last_error=True)
    api.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    api.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    previous = api.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    try:
        yield api
    finally:
        if previous:
            api.SetThreadDpiAwarenessContext(previous)


def read_plan(path):
    path = Path(path)
    if path.is_symlink() or path.stat().st_size > 4096:
        raise ValueError("Invalid cursor fixture plan")
    plan = json.loads(path.read_text(encoding="utf-8"))
    if (plan.get("format") != "screph.test-lab-cursor.v1"
            or plan.get("backend") not in {"selected", "windows_diagnostic"}
            or plan.get("image_size") != [768, 512]
            or plan.get("title") != "Screph Test Lab cursor " + str(plan.get("run_id"))):
        raise ValueError("Invalid cursor fixture identity or input choice")
    return plan


def window_rect(plan):
    with physical_desktop() as api:
        hwnd = wintypes.HWND(plan["window_id"])
        title = ctypes.create_unicode_buffer(256)
        pid = wintypes.DWORD()
        api.GetWindowTextW(hwnd, title, len(title))
        api.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if (not api.IsWindowVisible(hwnd) or title.value != plan["title"]
                or pid.value != plan["owner_pid"]):
            raise RuntimeError("The authorized test window is no longer available")
        rect, point = wintypes.RECT(), wintypes.POINT()
        if not api.GetClientRect(hwnd, ctypes.byref(rect)) or not api.ClientToScreen(hwnd, ctypes.byref(point)):
            raise ctypes.WinError(ctypes.get_last_error())
        width, height = rect.right - rect.left, rect.bottom - rect.top
        if width <= 0 or height <= 0 or width * height > 16_000_000:
            raise ValueError("Invalid test window dimensions")
        return point.x, point.y, width, height


def project_match(bbox, rect, image_size=(768, 512)):
    if not isinstance(bbox, (tuple, list)) or len(bbox) != 4:
        raise ValueError("Expected one image-space bounding box")
    x, y, w, h = map(float, bbox)
    iw, ih = image_size
    if (not all(math.isfinite(v) for v in (x, y, w, h))
            or x < 0 or y < 0 or w <= 0 or h <= 0 or x+w > iw or y+h > ih):
        raise ValueError("Detection is outside the authorized image")
    left, top, width, height = rect
    return round(left + (x+w/2) * width/iw), round(top + (y+h/2) * height/ih)


def capture_fixture(plan_path):
    import cv2
    import numpy as np
    from PIL import ImageGrab

    plan = read_plan(plan_path)
    left, top, width, height = window_rect(plan)
    with physical_desktop():
        capture = ImageGrab.grab(bbox=(left, top, left+width, top+height), all_screens=True)
    bgr = np.asarray(capture.convert("RGB"))[:, :, ::-1].copy()
    return cv2.resize(bgr, tuple(plan["image_size"]), interpolation=cv2.INTER_AREA)


def move_to_match(bbox, plan_path):
    """Move once inside the live fixture using its explicit input selection."""
    from screph_input.windows_native.backends import Win32InputApi, Win32SendInputBackend

    plan_path = Path(plan_path)
    plan = read_plan(plan_path)
    rect = window_rect(plan)
    target = project_match(bbox, rect, plan["image_size"])
    with physical_desktop() as api:
        api.WindowFromPoint.argtypes = [wintypes.POINT]
        api.WindowFromPoint.restype = wintypes.HWND
        api.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        api.GetAncestor.restype = wintypes.HWND
        window = api.WindowFromPoint(wintypes.POINT(*target))
        if api.GetAncestor(window, 2) != plan["window_id"]:
            raise RuntimeError("Another window covers the detected test object")
        before = Win32InputApi().cursor_position()
        if plan["backend"] == "selected":
            from screph_input.input_controller import move_to_area
            move_to_area((*target, 1, 1), pause_after=0.0)
        else:
            backend = Win32SendInputBackend()
            try:
                if not backend.move_to(*target):
                    raise RuntimeError("Diagnostic SendInput rejected cursor movement")
            finally:
                backend.cleanup()
        deadline = time.monotonic() + 1.0
        observed = Win32InputApi().cursor_position()
        while max(abs(a-b) for a, b in zip(observed, target)) > 2 and time.monotonic() < deadline:
            time.sleep(0.01)
            observed = Win32InputApi().cursor_position()
    output = plan_path.parent / "demo-output/cursor-receipt.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps({"run_id": plan["run_id"], "backend": plan["backend"],
        "bbox": list(bbox), "window_rect": rect, "before": before, "target": target,
        "observed": observed}), encoding="utf-8")

